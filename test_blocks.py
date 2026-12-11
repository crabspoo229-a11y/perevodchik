from text_blocks import group_blocks


def line(text, x, y, w=None, h=20):
    words, cx = [], x
    for word in text.split():
        ww = 11 * len(word)
        words.append({"text": word, "bounding_rect": {"x": cx, "y": y, "width": ww, "height": h}})
        cx += ww + 6
    return {"text": text, "words": words}


def texts(blocks):
    return sorted(b["text"] for b in blocks)


# 1. две колонки OCR склеил в одну строку: должны остаться два текста
two = line("New Game", 100, 100)
two["words"] += line("Load Game", 700, 100)["words"]
assert texts(group_blocks([two], 1)) == ["Load Game", "New Game"], texts(group_blocks([two], 1))

# 2. абзац из двух перенесённых строк склеивается в одно предложение
para = [line("You need to find the old key before the", 100, 200),
        line("guard comes back to the castle.", 100, 224)]
assert texts(group_blocks(para, 1)) == [
    "You need to find the old key before the guard comes back to the castle."]

# 3. два пункта меню друг под другом не склеиваются
menu = [line("Continue", 100, 300), line("Options", 100, 324), line("Quit Game", 100, 348)]
assert len(group_blocks(menu, 1)) == 3

# 4. короткая законченная реплика не склеивается со следующей
talk = [line("Hello there.", 100, 400), line("How are you doing today my friend", 100, 424)]
assert len(group_blocks(talk, 1)) == 2

# 5. соседние колонки одной высоты не склеиваются по вертикали
cols = [line("Attack power", 100, 500), line("Defense value", 500, 524)]
assert len(group_blocks(cols, 1)) == 2

# 6. мусор отбрасывается
assert group_blocks([line("|| ~~ 12 ::", 10, 10)], 1) == []

# масштаб OCR учитывается
big = line("Save game", 200, 400, h=40)
res = group_blocks([big], 2)
assert res[0]["box"][0] == 100 and res[0]["line_height"] == 20
print("tests ok")
