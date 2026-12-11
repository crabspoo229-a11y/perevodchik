"""Офлайн-переводчик экрана EN -> RU для игр (Windows 10 2004+ / 11).

Ctrl+Shift+T  включить/выключить
Ctrl+Shift+A  выбрать область
Ctrl+Shift+F  весь экран / область
Ctrl+Shift+S  перевести один раз (в режиме "только по клавише")
Ctrl+Shift+Q  выход
"""
import ctypes
import faulthandler
import os
import sys
import threading
import time
import traceback

# в exe без консоли stdout отсутствует, а библиотеки могут в него писать
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

import tkinter as tk
from tkinter import messagebox

import mss
from PIL import Image, ImageChops, ImageDraw, ImageFont
from winocr import recognize_pil_sync

from offline import Model, Translator
from text_blocks import group_blocks

INTERVAL = 0.3         # пауза между проверками экрана, секунды
MAX_SIDE = 2400        # предельный размер картинки для распознавания
KEY_COLOR = "#010203"  # этот цвет окна полностью прозрачен
OCR_HELP = ("Нет английского распознавания текста. PowerShell от администратора: "
            'Add-WindowsCapability -Online -Name "Language.OCR~~~en-US~0.0.1.0"')


def default_area(screen):
    """Нижняя часть экрана, где обычно идут субтитры и диалоги."""
    w, h = screen["width"], screen["height"]
    return (w // 8, h * 6 // 10, w * 7 // 8, h * 97 // 100)


def changed(old, new):
    """Заметно ли изменилась картинка (чтобы не распознавать одно и то же)."""
    if old is None or old.size != new.size:
        return True
    diff = ImageChops.difference(old, new).histogram()
    return sum(diff[25:]) > new.width * new.height * 0.002


def sample_colors(img, box):
    """Цвет фона и текста под надписью, чтобы перевод выглядел как оригинал."""
    left, top, right, bottom = (int(v) for v in box)
    crop = img.crop((max(0, left - 2), max(0, top - 1), min(img.width, right + 2),
                     min(img.height, bottom + 1)))
    colors = crop.getcolors(maxcolors=crop.width * crop.height + 1) or []
    if not colors:
        return "#101010", "#ffffff"
    groups = {}
    for count, (r, g, b) in colors:
        key = (r >> 4, g >> 4, b >> 4)
        n, sr, sg, sb = groups.get(key, (0, 0, 0, 0))
        groups[key] = (n + count, sr + r * count, sg + g * count, sb + b * count)
    n, sr, sg, sb = max(groups.values())
    bg = (sr // n, sg // n, sb // n)
    # текст: самые далёкие от фона цвета (верхняя четверть по расстоянию)
    far = sorted(((abs(r - bg[0]) + abs(g - bg[1]) + abs(b - bg[2]), count, (r, g, b))
                  for count, (r, g, b) in colors), reverse=True)
    total, take, acc = sum(c for c in (x[1] for x in far)), 0, [0, 0, 0]
    for dist, count, (r, g, b) in far:
        if dist < 90 or take > total * 0.25:
            break
        take += count
        acc[0] += r * count
        acc[1] += g * count
        acc[2] += b * count
    if take:
        fg = tuple(v // take for v in acc)
    else:
        fg = (255, 255, 255) if sum(bg) < 384 else (0, 0, 0)
    return "#%02x%02x%02x" % bg, "#%02x%02x%02x" % fg


def recognize(img, accurate=True):
    longest = max(img.size)
    if accurate:
        # мелкий текст Windows OCR читает заметно лучше после увеличения
        scale = 2.0 if longest < 1000 else 1.5 if longest < 1400 else 1.0
    else:
        scale = 1.5 if longest < 900 else 1.0
    scale = min(scale, MAX_SIDE / longest)
    small = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                       Image.LANCZOS if accurate else Image.BILINEAR)
    blocks = group_blocks(recognize_pil_sync(small, "en")["lines"], scale)
    for block in blocks:
        block["bg"], block["fg"] = sample_colors(img, block["box"])
    return blocks


def exclude_from_capture(window):
    user32 = ctypes.windll.user32
    hwnd = user32.GetAncestor(window.winfo_id(), 2)
    return hwnd, user32.SetWindowDisplayAffinity(hwnd, 0x11)


class App:
    def __init__(self):
        self.root = tk.Tk()
        with mss.mss() as sct:
            self.screen = dict(sct.monitors[1])  # основной монитор
        self.geometry = "{width}x{height}+{left}+{top}".format(**self.screen)
        self.root.overrideredirect(True)
        self.root.geometry(self.geometry)
        self.root.attributes("-topmost", True)
        self.root.attributes("-transparentcolor", KEY_COLOR)
        self.canvas = tk.Canvas(self.root, bg=KEY_COLOR, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)

        self.enabled = True
        self.full = False
        self.area = default_area(self.screen)
        self.manual = tk.BooleanVar(value=False)
        self.manual_flag = False      # копия для фонового потока
        self.accurate = tk.BooleanVar(value=True)
        self.accurate_flag = True
        self.single = False
        self.selecting = False
        self.version = 0
        self.result = None
        self.blocks = []
        self.shown = None
        self.keys_down = set()
        self.ocr_error = ""
        self.ocr_time = 0.0
        self.translator = Translator()

        self.root.update()
        self.setup_overlay()
        self.create_menu()
        threading.Thread(target=self.worker, daemon=True).start()
        self.root.after(80, self.tick)

    def setup_overlay(self):
        """Окно пропускает клики и не попадает в снимки экрана."""
        user32 = ctypes.windll.user32
        self.hwnd, ok = exclude_from_capture(self.root)
        style = user32.GetWindowLongW(self.hwnd, -20)
        # layered | transparent | toolwindow | noactivate
        user32.SetWindowLongW(self.hwnd, -20, style | 0x80000 | 0x20 | 0x80 | 0x08000000)
        if not ok:
            messagebox.showerror("Переводчик", "Нужна Windows 10 версии 2004 или новее.")
            sys.exit(1)

    def create_menu(self):
        menu = self.menu = tk.Toplevel(self.root)
        menu.title("Переводчик EN → RU")
        menu.geometry("+40+40")
        menu.resizable(False, False)
        menu.attributes("-topmost", True)
        menu.protocol("WM_DELETE_WINDOW", self.root.destroy)
        self.toggle_btn = tk.Button(menu, font=("Segoe UI", 14), fg="white", command=self.toggle)
        self.toggle_btn.pack(fill="x", padx=12, pady=(12, 6))
        self.mode_btn = tk.Button(menu, command=self.toggle_full)
        self.mode_btn.pack(fill="x", padx=12)
        tk.Button(menu, text="Выбрать область", command=self.select_area).pack(
            fill="x", padx=12, pady=6)
        tk.Checkbutton(menu, text="Только по клавише (меньше нагрузка)",
                       variable=self.manual, command=self.reset).pack()
        tk.Checkbutton(menu, text="Повышенная точность (медленнее)",
                       variable=self.accurate, command=self.reset).pack()
        tk.Label(menu, text="Непрозрачность перевода").pack()
        self.opacity = tk.Scale(menu, from_=40, to=100, orient="horizontal",
                                command=self.set_opacity)
        self.opacity.set(100)
        self.opacity.pack(fill="x", padx=12)
        tk.Button(menu, text="Выход", command=self.root.destroy).pack(fill="x", padx=12, pady=6)
        tk.Label(menu, justify="left", text=(
            "Ctrl+Shift+T — вкл/выкл\nCtrl+Shift+A — выбрать область\n"
            "Ctrl+Shift+F — весь экран / область\nCtrl+Shift+S — перевести один раз\n"
            "Ctrl+Shift+Q — выход")).pack()
        self.status = tk.Label(menu, fg="gray", wraplength=300, width=42, height=3)
        self.status.pack(pady=4)
        self.update_buttons()
        menu.update()
        exclude_from_capture(menu)

    def update_buttons(self):
        self.toggle_btn.configure(
            text="Перевод ВКЛЮЧЁН" if self.enabled else "Перевод ВЫКЛЮЧЕН",
            bg="#2e7d32" if self.enabled else "#8e2424")
        self.mode_btn.configure(
            text="Режим: весь экран" if self.full else "Режим: область (быстрее)")

    def set_opacity(self, value):
        self.root.attributes("-alpha", int(value) / 100)

    def reset(self):
        self.manual_flag = self.manual.get()
        self.accurate_flag = self.accurate.get()
        self.translator.beam = 4 if self.accurate_flag else 1
        self.translator.cache.clear()
        self.version += 1
        self.single = False
        self.result = None
        self.blocks = []
        self.shown = None
        self.translator.request([])
        self.canvas.delete("all")
        self.update_buttons()

    def toggle(self):
        self.enabled = not self.enabled
        self.reset()

    def toggle_full(self):
        self.full = not self.full
        self.reset()

    def current_area(self):
        if self.full:
            return (0, 0, self.screen["width"], self.screen["height"])
        return self.area

    def select_area(self):
        if self.selecting:
            return
        self.selecting = True
        self.reset()
        top = tk.Toplevel(self.root)
        top.overrideredirect(True)
        top.geometry(self.geometry)
        top.attributes("-alpha", 0.3)
        top.attributes("-topmost", True)
        canvas = tk.Canvas(top, cursor="cross", bg="black", highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        start = []

        def close():
            self.selecting = False
            top.destroy()
            self.reset()

        def press(e):
            start[:] = [e.x, e.y, canvas.create_rectangle(e.x, e.y, e.x, e.y,
                                                          outline="red", width=3)]

        def drag(e):
            if start:
                canvas.coords(start[2], start[0], start[1], e.x, e.y)

        def release(e):
            if not start:
                return
            x1, x2 = sorted((start[0], e.x))
            y1, y2 = sorted((start[1], e.y))
            if x2 - x1 >= 60 and y2 - y1 >= 30:
                self.area = (max(0, x1), max(0, y1), min(self.screen["width"], x2),
                             min(self.screen["height"], y2))
                self.full = False
            close()

        canvas.bind("<ButtonPress-1>", press)
        canvas.bind("<B1-Motion>", drag)
        canvas.bind("<ButtonRelease-1>", release)
        top.bind("<Escape>", lambda e: close())
        top.focus_force()

    def worker(self):
        last_image, last_version = None, -1
        with mss.mss() as sct:
            while True:
                single = self.single
                if not single:
                    time.sleep(INTERVAL)
                    single = self.single
                version = self.version
                if (not self.enabled or self.selecting
                        or (self.manual_flag and not single)):
                    time.sleep(0.1)
                    continue
                self.single = False
                try:
                    left, top, right, bottom = self.current_area()
                    shot = sct.grab({"left": self.screen["left"] + left,
                                     "top": self.screen["top"] + top,
                                     "width": right - left, "height": bottom - top})
                    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                    small = img.convert("L").resize((max(1, img.width // 4),
                                                     max(1, img.height // 4)))
                    if version == last_version and not single and not changed(last_image, small):
                        continue
                    last_image, last_version = small, version
                    started = time.time()
                    blocks = recognize(img, self.accurate_flag)
                    self.ocr_time = time.time() - started
                    for block in blocks:
                        b = block["box"]
                        block["box"] = [b[0] + left, b[1] + top, b[2] + left, b[3] + top]
                    self.result = (version, blocks)
                    self.ocr_error = ""
                except AssertionError:
                    self.ocr_error = OCR_HELP
                    time.sleep(5)
                except Exception as error:
                    self.ocr_error = f"Ошибка распознавания: {error!r}"
                    time.sleep(3)

    def pressed(self, key):
        """True один раз при нажатии Ctrl+Shift+клавиша (работает и в игре)."""
        state = ctypes.windll.user32.GetAsyncKeyState
        down = all(state(k) & 0x8000 for k in (0x11, 0x10, ord(key)))
        first = down and key not in self.keys_down
        (self.keys_down.add if down else self.keys_down.discard)(key)
        return first

    def tick(self):
        if self.pressed("Q"):
            self.root.destroy()
            return
        if self.pressed("T"):
            self.toggle()
        if self.pressed("F"):
            self.toggle_full()
        if self.pressed("A"):
            self.select_area()
        if self.pressed("S") and self.enabled:
            self.single = True

        result, self.result = self.result, None
        if result and result[0] == self.version and self.enabled:
            self.blocks = result[1]
            self.translator.request(b["text"] for b in self.blocks)
        if self.enabled and not self.selecting:
            self.draw()
        self.status.configure(text=(
            self.ocr_error or self.translator.error
            or (f"Готов. Распознавание {self.ocr_time:.1f} с, "
                f"перевод фразы {self.translator.last_time:.1f} с"
                if self.translator.ready else "Загружаю переводчик…"))[:200])
        ctypes.windll.user32.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0, 0x13)
        self.root.after(80, self.tick)

    def draw(self):
        items = []
        for block in self.blocks:
            text = self.translator.get(block["text"])
            if text:
                box = tuple(round(v / 2) * 2 for v in block["box"])
                items.append((box, text, round(block["line_height"]), block["bg"], block["fg"]))
        if items == self.shown:
            return
        self.shown = items
        self.canvas.delete("all")
        for (left, top, right, bottom), text, line_height, bg, fg in items:
            width = max(right - left, 60)
            height = bottom - top
            size = max(9, min(60, round(line_height * 0.95)))
            while True:
                item = self.canvas.create_text(left, top, text=text, width=width, anchor="nw",
                                               fill=fg, font=("Segoe UI", -size))
                x1, y1, x2, y2 = self.canvas.bbox(item)
                # русский текст длиннее английского: уменьшаем шрифт, пока не влезет в место оригинала
                if y2 - y1 <= height * 1.12 or size <= 9:
                    break
                self.canvas.delete(item)
                size -= 1
            back = self.canvas.create_rectangle(left - 2, top - 1, max(x2, right) + 2,
                                                max(y2, bottom) + 1, fill=bg, outline="")
            self.canvas.tag_lower(back, item)


def selftest(report):
    """Проверка собранного exe на сервере сборки: модель, OCR, окна."""
    log = open(report, "w", encoding="utf-8", buffering=1)
    # если что-то зависнет, в журнал попадёт место зависания
    faulthandler.dump_traceback_later(150, exit=True, file=log)

    def note(text):
        log.write(text + "\n")
        log.flush()

    # окно с сообщением на сервере некому закрыть
    messagebox.showerror = lambda title, text: note(f"messagebox: {text}")
    code = 0
    try:
        note("start")
        started = time.time()
        model = Model()
        note("model loaded")
        for text in ["The door is locked.", "NEW GAME", "You need to find the key. Be careful!"]:
            result = model.translate(text)
            note(f"{text} -> {result}")
            assert any("а" <= c <= "я" for c in result.lower()), "нет русского текста"
        note(f"translation ok, {time.time() - started:.1f} s")
        try:
            img = Image.new("RGB", (900, 200), "black")
            ImageDraw.Draw(img).text((40, 70), "The door is locked.", fill="white",
                                     font=ImageFont.truetype("arial.ttf", 40))
            note(f"ocr: {[b['text'] for b in recognize(img)]}")
        except AssertionError:
            note("ocr: на сервере нет английского OCR, не проверено")
        sample = Image.new("RGB", (200, 60), (20, 30, 60))
        ImageDraw.Draw(sample).rectangle((20, 20, 180, 40), fill=(240, 240, 200))
        bg, fg = sample_colors(sample, (10, 10, 190, 50))
        note(f"colors: bg={bg} fg={fg}")
        assert bg == "#141e3c" and fg[1:3] > "c0", "цвета определены неверно"
        note("gui start")
        app = App()
        app.full = True
        app.reset()
        note("gui created")
        app.root.after(8000, app.root.quit)
        app.root.mainloop()
        assert app.translator.ready, app.translator.error
        note(f"gui ok, ocr_error={app.ocr_error!r}")
    except BaseException:
        note(traceback.format_exc())
        code = 1
    log.close()
    os._exit(code)


if __name__ == "__main__":
    if sys.platform != "win32":
        sys.exit("Только для Windows.")
    if len(sys.argv) > 2 and sys.argv[1] == "--selftest":
        selftest(sys.argv[2])
    ctypes.windll.kernel32.CreateMutexW(None, False, "PerevodchikEnRu")
    if ctypes.windll.kernel32.GetLastError() == 183:
        sys.exit(0)  # уже запущен
    try:
        App().root.mainloop()
    except Exception:
        messagebox.showerror("Переводчик", traceback.format_exc()[-1500:])
