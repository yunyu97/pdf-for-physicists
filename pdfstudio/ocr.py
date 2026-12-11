"""Recognize text on scanned pages and add an invisible, selectable text layer.

The page image is read offline by RapidOCR (PP-OCR models, Apache-2.0;
English and Chinese). Each recognized word is written as invisible text
(render mode 3) exactly over the printed word, following any skew of the
scan, so selecting, copying, searching and underlining work, and other PDF
readers can copy the text after saving too.
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile

import numpy as np
import pymupdf
from PySide6.QtCore import QObject, Signal

OCR_DPI = 250
ASCII_FALLBACK = {"−": "-", "∼": "~", "ʼ": "'", "‘": "'", "’": "'",
                  "“": '"', "”": '"', "–": "-", "—": "-", "ﬁ": "fi",
                  "ﬂ": "fl"}

_FONTS = {}


def _font(name):
    f = _FONTS.get(name)
    if f is None:
        f = _FONTS[name] = pymupdf.Font(name)
    return f


def page_needs_ocr(page: pymupdf.Page) -> bool:
    """A page with (almost) no text but with images is a scan."""
    from .textlayout import display_textpage
    try:
        has_text = len(display_textpage(page).extractText().strip()) > 20
    except Exception:
        has_text = True
    if has_text:
        return False
    try:
        return bool(page.get_images(full=False))
    except Exception:
        return False


def render_for_ocr(page: pymupdf.Page, dpi=OCR_DPI):
    """RGB numpy image of the page as displayed (rotation applied)."""
    z = dpi / 72
    pix = page.get_pixmap(matrix=pymupdf.Matrix(z, z), colorspace=pymupdf.csRGB,
                          alpha=False, annots=False)
    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3).copy()
    return img, z


def _pick_font(word: str):
    """Smallest font that can encode the word, and the word to write."""
    w = "".join(ASCII_FALLBACK.get(c, c) for c in word)
    if all(ord(c) < 256 for c in w):
        return "helv", w
    cjk = _font("china-s")
    if all(cjk.has_glyph(ord(c)) for c in w):
        return "china-s", w
    # keep what the CJK font can encode; drop the rest
    return "china-s", "".join(c for c in w if cjk.has_glyph(ord(c))) or "?"


def add_text_layer(page: pymupdf.Page, words, zoom: float) -> int:
    """Write OCR words as invisible text. words: [(text, score, quad_px)].

    quad_px corners are tl, tr, br, bl in pixels of the image rendered at
    `zoom` (display orientation). Returns the number of words written.
    """
    derot = page.derotation_matrix if page.rotation else None
    n = 0
    for text, score, quad in words:
        text = (text or "").strip()
        if not text or score < 0.3:
            continue
        tl, tr, br, bl = [pymupdf.Point(x / zoom, y / zoom) for x, y in quad]
        base_len = abs(br - bl)
        height = (abs(bl - tl) + abs(br - tr)) / 2
        if base_len < 1 or height < 2:
            continue
        angle = math.degrees(math.atan2(br.y - bl.y, br.x - bl.x))
        fontname, w = _pick_font(text)
        fs = height * 0.78
        natural = _font(fontname).text_length(w, fs) or 1.0
        sx = base_len / natural
        # baseline sits ~22% of the box height above the box bottom
        up = pymupdf.Point(tl.x - bl.x, tl.y - bl.y) * (0.22)
        origin = bl + up
        if derot is not None:
            origin = origin * derot
            angle -= page.rotation
        # pymupdf.Matrix(deg) turns counter-clockwise on screen (y points down)
        mat = pymupdf.Matrix(sx, 0, 0, 1, 0, 0) * pymupdf.Matrix(-angle)
        try:
            page.insert_text(origin, w, fontsize=fs, fontname=fontname, render_mode=3,
                             morph=(origin, mat))
            n += 1
        except Exception:
            continue
    return n


class OcrEngine(QObject):
    """Text recognition in a separate worker process.

    A process (not a thread) keeps the window responsive however long the
    model runs, and a crash in the OCR library can't take the app down.
    """
    pageDone = Signal(int, object, float)     # pno, words, zoom
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc = None
        self.ready = False
        self._buf = b""
        self._queue = []       # requests waiting for the worker to start
        self._meta = {}        # id -> (pno, zoom)
        self._next = 1
        self._dir = tempfile.mkdtemp(prefix="pdfstudio_ocr_")

    def _start(self):
        from PySide6.QtCore import QProcess, QProcessEnvironment
        self.proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONIOENCODING", "utf-8")
        env.insert("OMP_NUM_THREADS", "4")
        self.proc.setProcessEnvironment(env)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        if getattr(sys, "frozen", False):
            self.proc.start(sys.executable, ["--ocr-text-worker"])
        else:
            main = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "run_pdfstudio.py")
            self.proc.start(sys.executable, [main, "--ocr-text-worker"])

    def request(self, pno, img, zoom):
        rid = self._next
        self._next += 1
        path = os.path.join(self._dir, f"p{rid}.png")
        from PIL import Image
        Image.fromarray(img).save(path)
        self._meta[rid] = (pno, zoom)
        msg = (json.dumps({"id": rid, "image": path}) + "\n").encode()
        if self.ready:
            self.proc.write(msg)
        else:
            self._queue.append(msg)
            if self.proc is None:
                self._start()

    def _read(self):
        self._buf += bytes(self.proc.readAllStandardOutput())
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            try:
                msg = json.loads(line.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                continue
            if "ready" in msg:
                if msg["ready"]:
                    self.ready = True
                    for m in self._queue:
                        self.proc.write(m)
                    self._queue.clear()
                else:
                    self.failed.emit(msg.get("error", "the text reader could not start"))
            elif msg.get("error"):
                self.failed.emit(msg["error"])
            else:
                pno, zoom = self._meta.pop(int(msg["id"]), (-1, 1.0))
                words = [(t, s, [tuple(p) for p in b]) for t, s, b in msg.get("words", [])]
                self.pageDone.emit(pno, words, zoom)

    def _finished(self, code, status):
        busy = bool(self._meta)
        err = bytes(self.proc.readAllStandardError()).decode("utf-8", "replace")[-400:] if self.proc else ""
        self.proc = None
        self.ready = False
        if busy:
            self._meta.clear()
            self._queue.clear()
            self.failed.emit(f"the text reader stopped (code {code}). {err.strip()}")

    def stop(self):
        self._meta.clear()
        self._queue.clear()
        if self.proc is not None:
            self.proc.kill()
            self.proc.waitForFinished(3000)
