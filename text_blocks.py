"""Объединение распознанных строк в абзацы."""
import re

MIN_LETTERS = 3  # более короткие надписи не переводятся


def line_box(line, scale):
    rects = [w["bounding_rect"] for w in line["words"]]
    return [min(r["x"] for r in rects) / scale,
            min(r["y"] for r in rects) / scale,
            max(r["x"] + r["width"] for r in rects) / scale,
            max(r["y"] + r["height"] for r in rects) / scale]


def group_blocks(lines, scale):
    """Объединяет соседние строки абзаца, чтобы переводить предложение целиком."""
    items = sorted(((line_box(l, scale), l["text"].strip()) for l in lines if l["words"]),
                   key=lambda item: (item[0][1], item[0][0]))
    blocks = []
    for box, text in items:
        height = box[3] - box[1]
        for block in blocks:
            b, h = block["box"], block["line_height"]
            if (-0.3 * h <= box[1] - b[3] <= 0.7 * h
                    and abs(box[0] - b[0]) <= 1.5 * h
                    and 0.7 <= height / h <= 1.4):
                block["text"] += " " + text
                block["box"] = [min(b[0], box[0]), b[1], max(b[2], box[2]), max(b[3], box[3])]
                break
        else:
            blocks.append({"box": box, "text": text, "line_height": height})
    return [b for b in blocks if len(re.findall("[A-Za-z]", b["text"])) >= MIN_LETTERS]
