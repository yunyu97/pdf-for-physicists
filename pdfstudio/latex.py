"""Equation image -> LaTeX, using the local pix2tex model.

The model runs in a separate worker process (this same program started
with --ocr-worker) so the viewer stays responsive and its memory is only
used while you are converting equations. Requests/replies are JSON lines.
"""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile

from .ocr_worker import postprocess  # noqa: F401

# ------------------------------------------------------------------- GUI
from PySide6.QtCore import QObject, QProcess, Qt, Signal, QByteArray  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage, QPixmap  # noqa: E402
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel,  # noqa: E402
                               QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout)


class LatexEngine(QObject):
    """Owns the worker process; one request at a time."""
    ready = Signal()
    result = Signal(int, str, str)   # id, latex, error
    failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.proc: QProcess | None = None
        self.is_ready = False
        self._buf = b""
        self._next = 1
        self._pending: list[str] = []
        self._tmpdir = tempfile.mkdtemp(prefix="pdfstudio_eq_")

    def start(self):
        if self.proc is not None:
            return
        self.proc = QProcess(self)
        env = self.proc.processEnvironment()
        from PySide6.QtCore import QProcessEnvironment
        env = QProcessEnvironment.systemEnvironment()
        env.insert("OMP_NUM_THREADS", "4")
        env.insert("OPENBLAS_NUM_THREADS", "2")
        env.insert("PYTHONIOENCODING", "utf-8")
        self.proc.setProcessEnvironment(env)
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._finished)
        if getattr(sys, "frozen", False):
            self.proc.start(sys.executable, ["--ocr-worker"])
        else:
            main = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "run_pdfstudio.py")
            self.proc.start(sys.executable, [main, "--ocr-worker"])

    def request(self, png_bytes: bytes) -> int:
        rid = self._next
        self._next += 1
        path = os.path.join(self._tmpdir, f"eq{rid}.png")
        with open(path, "wb") as f:
            f.write(png_bytes)
        msg = json.dumps({"id": rid, "image": path}) + "\n"
        if self.is_ready:
            self.proc.write(msg.encode())
        else:
            self._pending.append(msg)
            self.start()
        return rid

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
                    self.is_ready = True
                    self.ready.emit()
                    for m in self._pending:
                        self.proc.write(m.encode())
                    self._pending.clear()
                else:
                    self.failed.emit(msg.get("error", "unknown error"))
            else:
                self.result.emit(int(msg.get("id") or 0), msg.get("latex", ""),
                                 msg.get("error", ""))

    def _finished(self, code, status):
        err = bytes(self.proc.readAllStandardError()).decode("utf-8", "replace")[-600:] if self.proc else ""
        was_ready = self.is_ready
        self.proc = None
        self.is_ready = False
        if self._pending or not was_ready:
            self._pending.clear()
            self.failed.emit(f"The equation reader stopped (code {code}).\n{err}")

    def stop(self):
        if self.proc is not None:
            self.proc.kill()
            self.proc.waitForFinished(2000)


def render_latex_preview(latex: str, dpi=140) -> QPixmap | None:
    """Render LaTeX with matplotlib mathtext (no TeX install needed)."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        matplotlib.rcParams["mathtext.fontset"] = "cm"
        from matplotlib import mathtext  # noqa: F401
        from matplotlib.figure import Figure
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        s = latex.replace("\\\\", " ").replace("&", "")
        s = s.replace("\\displaystyle", "").replace("\\textstyle", "")
        fig = Figure(figsize=(0.01, 0.01))
        fig.text(0, 0, f"${s}$", fontsize=15)
        buf = io.BytesIO()
        FigureCanvasAgg(fig)
        fig.savefig(buf, dpi=dpi, format="png", bbox_inches="tight", pad_inches=0.08,
                    transparent=False, facecolor="white")
        img = QImage.fromData(QByteArray(buf.getvalue()))
        return QPixmap.fromImage(img)
    except Exception:
        return None


FORMATS = [
    ("Inline  $ … $", "${}$"),
    ("Display  \\[ … \\]", "\\[\n{}\n\\]"),
    ("equation environment", "\\begin{{equation}}\n{}\n\\end{{equation}}"),
    ("Display  $$ … $$", "$${}$$"),
    ("LaTeX only", "{}"),
]


class LatexDialog(QDialog):
    # render scales tried in turn by "Try again" (pix2tex is scale-sensitive)
    SCALES = (2.6, 1.8, 2.2, 3.2, 1.4)

    def __init__(self, engine: LatexEngine, render, settings, parent=None):
        """render(scale) -> PNG bytes of the equation."""
        super().__init__(parent)
        self.render = render
        self.attempt = 0
        crop_png = render(self.SCALES[0])
        self.setWindowTitle("Equation → LaTeX")
        self.resize(760, 560)
        self.engine = engine
        self.settings = settings
        self.rid = -1
        lay = QVBoxLayout(self)

        lay.addWidget(QLabel("<b>From the PDF</b>"))
        src = QLabel()
        pm = QPixmap()
        pm.loadFromData(crop_png)
        if pm.width() > 720:
            pm = pm.scaledToWidth(720, Qt.SmoothTransformation)
        src.setPixmap(pm)
        src.setStyleSheet("background: white; padding: 6px; border: 1px solid #ccc;")
        sa = QScrollArea()
        sa.setWidget(src)
        sa.setWidgetResizable(True)
        sa.setMaximumHeight(min(220, pm.height() + 30))
        lay.addWidget(sa)

        lay.addWidget(QLabel("<b>LaTeX</b> (you can edit it)"))
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText("Reading the equation…")
        f = self.edit.font()
        f.setFamily("Consolas")
        f.setPointSize(11)
        self.edit.setFont(f)
        self.edit.setMaximumHeight(110)
        self.edit.textChanged.connect(self._preview_later)
        lay.addWidget(self.edit)

        lay.addWidget(QLabel("<b>Preview</b>"))
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet("background: white; padding: 6px; border: 1px solid #ccc;")
        self.preview.setMinimumHeight(90)
        psa = QScrollArea()
        psa.setWidget(self.preview)
        psa.setWidgetResizable(True)
        lay.addWidget(psa, 1)

        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        row = QHBoxLayout()
        row.addWidget(QLabel("Copy as:"))
        self.fmt = QComboBox()
        for label, _ in FORMATS:
            self.fmt.addItem(label)
        self.fmt.setCurrentIndex(int(settings.value("latex/format", 0)))
        row.addWidget(self.fmt)
        row.addStretch(1)
        self.retry_btn = QPushButton("Try again")
        self.retry_btn.setToolTip("Read the equation again at a different resolution; "
                                  "long formulas often come out better on another try")
        self.retry_btn.setEnabled(False)
        self.retry_btn.clicked.connect(self.retry)
        row.addWidget(self.retry_btn)
        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setDefault(True)
        self.copy_btn.setEnabled(False)
        self.copy_btn.clicked.connect(self.copy)
        row.addWidget(self.copy_btn)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        lay.addLayout(row)

        from PySide6.QtCore import QTimer
        self._pt = QTimer(self, singleShot=True, interval=350, timeout=self._update_preview)

        engine.result.connect(self._on_result)
        engine.failed.connect(self._on_failed)
        engine.ready.connect(lambda: self.status.setText("Reading the equation…"))
        if not engine.is_ready:
            self.status.setText("Starting the equation reader (takes a few seconds the first time)…")
        else:
            self.status.setText("Reading the equation…")
        self.rid = engine.request(crop_png)

    def _on_result(self, rid, latex, err):
        if rid != self.rid:
            return
        if err:
            self.status.setText(f"<span style='color:#b00'>Could not read it: {err}</span>")
            self.retry_btn.setEnabled(True)
            return
        self.retry_btn.setEnabled(True)
        self.edit.setPlainText(latex)
        self.copy_btn.setEnabled(True)
        self.status.setText("Done. Compare the preview with the original, fix anything if "
                            "needed, then Copy.")
        self.copy_btn.setFocus()

    def retry(self):
        self.attempt += 1
        z = self.SCALES[self.attempt % len(self.SCALES)]
        self.retry_btn.setEnabled(False)
        self.status.setText(f"Reading again (try {self.attempt + 1})…")
        self.rid = self.engine.request(self.render(z))

    def _on_failed(self, msg):
        low = "memory" in msg.lower()
        hint = (" Your computer is low on memory; close some programs and try again."
                if low else "")
        self.status.setText(f"<span style='color:#b00'>The equation reader could not start: "
                            f"{msg.strip()[:300]}.{hint}</span>")

    def _preview_later(self):
        self.copy_btn.setEnabled(bool(self.edit.toPlainText().strip()))
        self._pt.start()

    def _update_preview(self):
        s = self.edit.toPlainText().strip()
        if not s:
            self.preview.clear()
            return
        pm = render_latex_preview(s)
        if pm is None:
            self.preview.setText("(Preview can't draw this construct, but the LaTeX may "
                                 "still be fine.)")
        else:
            self.preview.setPixmap(pm)

    def done(self, r):
        for sig, slot in ((self.engine.result, self._on_result),
                          (self.engine.failed, self._on_failed)):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        super().done(r)

    def copy(self):
        s = self.edit.toPlainText().strip()
        if not s:
            return
        i = self.fmt.currentIndex()
        self.settings.setValue("latex/format", i)
        QGuiApplication.clipboard().setText(FORMATS[i][1].format(s))
        self.status.setText("Copied to the clipboard.")
        self.accept()
