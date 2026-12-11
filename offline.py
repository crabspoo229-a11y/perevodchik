"""Офлайн-перевод EN -> RU (модель OPUS-MT, только процессор)."""
import os
import re
import sys
import threading
import time

import ctranslate2
import sentencepiece


def model_dir():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "model")


class Model:
    beam = 4

    def __init__(self, path=None):
        path = path or model_dir()
        # три потока: одно ядро остаётся игре и системе
        self.engine = ctranslate2.Translator(path, device="cpu", compute_type="int8",
                                             inter_threads=1, intra_threads=max(1, min(3, (os.cpu_count() or 2) - 1)))
        # модель читается из памяти: путь с русскими буквами не помеха
        self.source = self._spm(os.path.join(path, "source.spm"))
        self.target = self._spm(os.path.join(path, "target.spm"))

    @staticmethod
    def _spm(path):
        with open(path, "rb") as f:
            return sentencepiece.SentencePieceProcessor(model_proto=f.read())

    def translate(self, text):
        text = re.sub(r"(?<!\w)\|(?!\w)", "I", text)  # частая ошибка OCR
        # надписи ЗАГЛАВНЫМИ модель переводит заметно хуже
        if text.isupper():
            text = text.capitalize()
        parts = [p for p in re.split(r"(?<=[.!?])\s+", text) if p]
        tokens = [self.source.encode(p, out_type=str)[:200] + ["</s>"] for p in parts]
        results = self.engine.translate_batch(tokens, beam_size=self.beam, max_decoding_length=256,
                                              repetition_penalty=1.2)
        return " ".join(self.target.decode(r.hypotheses[0]) for r in results)


class Translator:
    """Переводит в фоне только то, что сейчас на экране. Помнит готовое."""

    def __init__(self):
        self.cache = {}
        self.beam = 4
        self.wanted = []
        self.error = ""
        self.ready = False
        self.last_time = 0.0
        self.event = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def request(self, texts):
        self.wanted = list(texts)
        self.event.set()

    def get(self, text):
        return self.cache.get(text)

    def _run(self):
        try:
            model = Model()
            model.translate("Hello.")  # прогрев: первая фраза не будет медленной
        except Exception as error:
            self.error = f"Не удалось загрузить модель: {error}"
            return
        self.ready = True
        while True:
            self.event.wait()
            self.event.clear()
            while True:
                text = next((t for t in self.wanted if t not in self.cache), None)
                if text is None:
                    break
                try:
                    if len(self.cache) > 3000:
                        self.cache.clear()
                    started = time.time()
                    model.beam = self.beam
                    self.cache[text] = model.translate(text)
                    self.last_time = time.time() - started
                except Exception as error:
                    self.error = f"Ошибка перевода: {error}"
                    self.cache[text] = text
                time.sleep(0.01)
