"""Разбор результата распознавания: строки -> фразы и абзацы."""
import re
import statistics

MIN_LETTERS = 3      # более короткие надписи не переводятся
GAP_FACTOR = 1.5     # разрыв между словами шире 1.5 высот строки = другая надпись
TERMINAL = (".", "!", "?", "…", '"', "”", "»")


def _segments(line, scale):
    """Делит строку OCR на куски там, где между словами большой разрыв.

    Windows OCR склеивает в одну строку тексты из соседних колонок и кнопок,
    поэтому половина строки переводилась вместе с чужой половиной.
    """
    words = [w for w in line["words"] if w["text"].strip()]
    if not words:
        return []
    rects = sorted(((w["bounding_rect"], w["text"]) for w in words), key=lambda p: p[0]["x"])
    heights = [r["height"] for r, _ in rects]
    h = statistics.median(heights) / scale
    parts, current = [], [rects[0]]
    for prev, cur in zip(rects, rects[1:]):
        gap = (cur[0]["x"] - (prev[0]["x"] + prev[0]["width"])) / scale
        if gap > GAP_FACTOR * h:
            parts.append(current)
            current = []
        current.append(cur)
    parts.append(current)
    items = []
    for part in parts:
        box = [min(r["x"] for r, _ in part) / scale, min(r["y"] for r, _ in part) / scale,
               max(r["x"] + r["width"] for r, _ in part) / scale,
               max(r["y"] + r["height"] for r, _ in part) / scale]
        text = " ".join(t for _, t in part).strip()
        items.append({"box": box, "text": text, "h": box[3] - box[1]})
    return items


def _can_join(block, item):
    last = block["last"]
    h = last["h"]
    top_gap = item["box"][1] - last["box"][3]
    if not (-0.25 * h <= top_gap <= 0.8 * h):
        return False
    if not 0.75 <= item["h"] / h <= 1.33:
        return False
    left = abs(item["box"][0] - last["box"][0])
    centre = abs((item["box"][0] + item["box"][2]) / 2 - (last["box"][0] + last["box"][2]) / 2)
    if min(left, centre) > 0.7 * h:
        return False
    overlap = min(item["box"][2], last["box"][2]) - max(item["box"][0], last["box"][0])
    narrow = min(item["box"][2] - item["box"][0], last["box"][2] - last["box"][0])
    if overlap < 0.5 * narrow:
        return False
    # короткие надписи в 1-2 слова (меню, кнопки) - не части абзаца
    if len(last["text"].split()) < 3:
        return False
    last_width = last["box"][2] - last["box"][0]
    widest = max(block["box"][2] - block["box"][0], item["box"][2] - item["box"][0])
    # строка абзаца, которая перенеслась, почти доходит до края блока
    if last_width < 0.6 * widest:
        return False
    # законченное предложение на короткой строке: следующая строка - новая фраза
    if last["text"].endswith(TERMINAL) and last_width < 0.9 * widest:
        return False
    return True


def group_blocks(lines, scale):
    items = []
    for line in lines:
        items.extend(_segments(line, scale))
    items.sort(key=lambda i: (round(i["box"][1] / max(i["h"], 1)), i["box"][0]))
    items.sort(key=lambda i: (i["box"][1], i["box"][0]))
    blocks = []
    for item in items:
        for block in blocks:
            if _can_join(block, item):
                b = block["box"]
                block["box"] = [min(b[0], item["box"][0]), b[1], max(b[2], item["box"][2]),
                                max(b[3], item["box"][3])]
                block["text"] += " " + item["text"]
                block["last"] = item
                block["lines"] += 1
                break
        else:
            blocks.append({"box": list(item["box"]), "text": item["text"],
                           "last": item, "line_height": item["h"], "lines": 1})
    result = []
    for block in blocks:
        text = re.sub(r"\s+", " ", block["text"]).strip()
        letters = len(re.findall("[A-Za-z]", text))
        # мусор распознавания: мало букв относительно длины
        if letters < MIN_LETTERS or letters < 0.5 * len(text.replace(" ", "")):
            continue
        block["text"] = text
        block.pop("last")
        result.append(block)
    return result
