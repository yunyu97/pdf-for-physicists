"""Record the one-minute silent demo of PDF For Physicists.

Drives the real app (real underline engine, OCR, editing and links) with a
simulated cursor, draws captions, and pipes frames to ffmpeg.

    .venv\\Scripts\\python scripts\\record_demo.py demo\\JHEP11-2025-022.pdf out.mp4 poster.jpg
"""
import math
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QGuiApplication, QImage, QKeyEvent, QMouseEvent,
                           QPainter, QPainterPath, QPen, QPixmap, QPolygonF)
from PySide6.QtWidgets import QApplication, QDialog, QToolBar

FPS = 25
W, H = 1920, 1080
PDF, OUT, POSTER = sys.argv[1], sys.argv[2], sys.argv[3]
SCAN = sys.argv[4] if len(sys.argv) > 4 else os.path.join(ROOT, "test_pdfs", "photocopy.pdf")
COVER = sys.argv[5] if len(sys.argv) > 5 else os.path.join(ROOT, "demo", "cover.pdf")

QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
app = QApplication(sys.argv)
app.setStyle("Fusion")
app.setApplicationName("PDF For Physicists")
if app.platformName() == "offscreen":
    # cloud recording: no desktop, so use the normal Windows UI font explicitly
    # (offscreen Qt would otherwise pick the first installed font)
    app.setFont(QFont("Segoe UI", 9))

from PySide6.QtWidgets import QMessageBox  # noqa: E402

# The window is off-screen (and in CI there is nobody to click): answer every
# prompt automatically so no hidden dialog can ever block the recording.
def _auto(kind, answer):
    def f(*a, **k):
        print(f"[auto-answered {kind}] {a[2] if len(a) > 2 else ''}"[:200], flush=True)
        return answer
    return staticmethod(f)
QMessageBox.question = _auto("question", QMessageBox.Discard)
QMessageBox.warning = _auto("warning", QMessageBox.Ok)
QMessageBox.information = _auto("information", QMessageBox.Ok)
QMessageBox.critical = _auto("critical", QMessageBox.Ok)

from pdfstudio import annots as A  # noqa: E402
from pdfstudio import editing as E  # noqa: E402
from pdfstudio import latex as LX  # noqa: E402
from pdfstudio.icons import asset  # noqa: E402
from pdfstudio.mainwindow import MainWindow  # noqa: E402

import imageio_ffmpeg  # noqa: E402
import pymupdf  # noqa: E402


def ease(t):
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, t)))


class Recorder:
    def __init__(self, win: MainWindow):
        self.win = win
        self.cursor = QPointF(win.width() * 0.5, win.height() * 0.6)
        self.pressed = False
        self.caption = ("", "")
        self.cap_alpha = 0.0
        self.cap_target = 0.0
        self.frames = 0
        self.poster_at = None
        self.overlay = None        # (before QImage, after QImage) comparison card
        ff = imageio_ffmpeg.get_ffmpeg_exe()
        self.ff = subprocess.Popen(
            [ff, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
             "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264",
             "-pix_fmt", "yuv420p", "-crf", "23", "-preset", "slow",
             "-movflags", "+faststart", OUT], stdin=subprocess.PIPE)

    # ------------------------------------------------------------- output
    def _compose(self):
        win = self.win
        sx = W / win.width()
        img = QImage(W, H, QImage.Format_RGB888)
        img.fill(QColor("#dcdcff"))
        p = QPainter(img)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
        base = win.grab()
        p.drawPixmap(QRectF(0, 0, W, H), base, QRectF(base.rect()))
        # dialogs and tooltips are separate windows: paint them on top
        for tl in QApplication.topLevelWidgets():
            if tl is win or not tl.isVisible() or not tl.isWindow():
                continue
            if tl.width() < 5:
                continue
            off = tl.mapToGlobal(QPoint(0, 0)) - win.mapToGlobal(QPoint(0, 0))
            pm = tl.grab()
            r = QRectF(off.x() * sx, off.y() * sx, tl.width() * sx, tl.height() * sx)
            # soft shadow
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 60))
            p.drawRoundedRect(r.adjusted(6, 8, 10, 14), 6, 6)
            p.drawPixmap(r, pm, QRectF(pm.rect()))
        if self.overlay:
            self._draw_overlay(p)
        self._draw_caption(p)
        self._draw_cursor(p, self.cursor.x() * sx, self.cursor.y() * sx)
        p.end()
        return img

    def _draw_overlay(self, p):
        before, after = self.overlay
        iw = 1560
        bh = int(before.height() * iw / before.width())
        ah = int(after.height() * iw / after.width())
        x = (W - iw) / 2
        top = 150
        card = QRectF(x - 40, top - 30, iw + 80, bh + ah + 170)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 70))
        p.drawRoundedRect(card.adjusted(8, 10, 12, 16), 18, 18)
        p.setBrush(QColor(255, 255, 255))
        p.drawRoundedRect(card, 18, 18)
        f = QFont("Segoe UI", 1)
        f.setPixelSize(30)
        f.setBold(True)
        p.setFont(f)
        y = top
        for label, img, h, color in (("Before", before, bh, "#b3261e"), ("After", after, ah, "#1e7b34")):
            p.setPen(QColor(color))
            p.drawText(QRectF(x, y - 6, 400, 44), Qt.AlignLeft | Qt.AlignVCenter, label)
            y += 44
            p.drawImage(QRectF(x, y, iw, h), img)
            y += h + 30

    def _draw_caption(self, p):
        a = self.cap_alpha
        if a <= 0.01 or not self.caption[0]:
            return
        title, sub = self.caption
        f1 = QFont("Segoe UI", 1)
        f1.setPixelSize(40)
        f1.setBold(True)
        f2 = QFont("Segoe UI", 1)
        f2.setPixelSize(26)
        p.setFont(f1)
        w1 = p.fontMetrics().horizontalAdvance(title)
        p.setFont(f2)
        w2 = p.fontMetrics().horizontalAdvance(sub) if sub else 0
        bw = max(w1, w2) + 80
        bh = 74 + (44 if sub else 0)
        r = QRectF((W - bw) / 2, H - bh - 46, bw, bh)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(22, 24, 40, int(215 * a)))
        p.drawRoundedRect(r, 18, 18)
        p.setPen(QColor(255, 255, 255, int(255 * a)))
        p.setFont(f1)
        p.drawText(QRectF(r.x(), r.y() + 14, bw, 50), Qt.AlignHCenter | Qt.AlignVCenter, title)
        if sub:
            p.setFont(f2)
            p.setPen(QColor(214, 214, 255, int(255 * a)))
            p.drawText(QRectF(r.x(), r.y() + 66, bw, 40), Qt.AlignHCenter | Qt.AlignVCenter, sub)

    def _draw_cursor(self, p, x, y):
        s = 1.45
        pts = [(0, 0), (0, 25), (6.5, 19), (11, 29), (15, 27.3), (10.6, 17.6), (19, 17.6)]
        poly = QPolygonF([QPointF(x + a * s, y + b * s) for a, b in pts])
        if self.pressed:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 170, 0, 110))
            p.drawEllipse(QPointF(x, y), 20, 20)
        p.setPen(QPen(QColor(0, 0, 0), 2.2))
        p.setBrush(QColor(255, 255, 255))
        p.drawPolygon(poly)

    def frame(self, n=1):
        for _ in range(n):
            for _ in range(2):
                app.processEvents()
            # caption fade
            if abs(self.cap_alpha - self.cap_target) > 1e-3:
                step = 1 / 7
                self.cap_alpha += step if self.cap_target > self.cap_alpha else -step
                self.cap_alpha = max(0.0, min(1.0, self.cap_alpha))
            img = self._compose()
            self.ff.stdin.write(bytes(img.constBits())[: W * H * 3] if img.bytesPerLine() == W * 3
                                else self._packed(img))
            self.frames += 1
            if self.poster_at is not None and self.frames == self.poster_at:
                img.save(POSTER, quality=90)

    @staticmethod
    def _packed(img):
        bpl = img.bytesPerLine()
        raw = bytes(img.constBits())
        return b"".join(raw[y * bpl: y * bpl + W * 3] for y in range(H))

    def hold(self, sec):
        self.frame(max(1, int(sec * FPS)))

    def say(self, title, sub=""):
        if self.cap_alpha > 0 and self.caption[0]:
            self.cap_target = 0
            while self.cap_alpha > 0:
                self.frame()
        self.caption = (title, sub)
        self.cap_target = 1

    def hide_caption(self):
        self.cap_target = 0

    # ------------------------------------------------------------- input
    def _target(self, pos: QPointF):
        w = self.win.childAt(pos.toPoint())
        return w or self.win

    def _send(self, kind, pos, button=Qt.NoButton, mods=Qt.NoModifier):
        w = self._target(pos)
        local = QPointF(w.mapFrom(self.win, pos.toPoint()))
        t = {"press": QEvent.MouseButtonPress, "move": QEvent.MouseMove,
             "release": QEvent.MouseButtonRelease}[kind]
        buttons = Qt.LeftButton if (self.pressed and kind != "release") else Qt.NoButton
        if kind == "press":
            buttons = Qt.LeftButton
        ev = QMouseEvent(t, local, QPointF(w.mapToGlobal(local.toPoint())),
                         button, buttons, mods)
        QApplication.sendEvent(w, ev)

    def move(self, to: QPointF, sec=0.6, path=None, mods=Qt.NoModifier):
        start = QPointF(self.cursor)
        n = max(2, int(sec * FPS))
        for i in range(1, n + 1):
            t = ease(i / n)
            if path is not None:
                self.cursor = path(t)
            else:
                self.cursor = start + (to - start) * t
            self._send("move", self.cursor, mods=mods)
            self.frame()

    def click(self, mods=Qt.NoModifier, hold=0.12):
        self.pressed = True
        self._send("press", self.cursor, Qt.LeftButton, mods)
        self.frame(max(1, int(hold * FPS)))
        self.pressed = False
        self._send("release", self.cursor, Qt.LeftButton, mods)
        self.frame()

    def drag(self, to: QPointF, sec=1.0, path=None):
        self.pressed = True
        self._send("press", self.cursor, Qt.LeftButton)
        self.frame(2)
        self.move(to, sec, path)
        self._send("release", self.cursor, Qt.LeftButton)
        self.pressed = False
        self.frame(2)

    # ------------------------------------------------------------- helpers
    def page_pt(self, pno, x, y) -> QPointF:
        v = self.win.view
        pw = v.pages[pno]
        return QPointF(pw.mapTo(self.win, QPoint(int(x * v.zoom), int(y * v.zoom))))

    def tool_pos(self, name) -> QPointF:
        tb = [t for t in self.win.findChildren(QToolBar) if t.objectName() == "tooltb"][0]
        btn = tb.widgetForAction(self.win.tool_actions[name])
        c = btn.rect().center()
        return QPointF(btn.mapTo(self.win, c))

    def pick_tool(self, name, sec=0.7):
        self.move(self.tool_pos(name), sec)
        self.click()
        self.win._set_tool(name)
        self.frame(3)

    def scroll_to(self, y_target, sec=0.8):
        sb = self.win.view.verticalScrollBar()
        y0 = sb.value()
        n = max(2, int(sec * FPS))
        for i in range(1, n + 1):
            sb.setValue(int(y0 + (y_target - y0) * ease(i / n)))
            self.frame()

    def zoom_to(self, z, anchor_page_pt, sec=0.8):
        v = self.win.view
        z0 = v.zoom
        n = max(2, int(sec * FPS))
        for i in range(1, n + 1):
            pno, x, y = anchor_page_pt
            a = self.page_pt(pno, x, y)
            vp = v.viewport().mapFrom(self.win, a.toPoint())
            v.set_zoom(z0 + (z - z0) * ease(i / n), vp)
            self.frame()

    def close(self):
        self.ff.stdin.close()
        self.ff.wait()


# ---------------------------------------------------------------- cards
def card(rec, sec, lines, fade_in=True, fade_out=True):
    logo = QPixmap(asset("logo.png"))
    n = int(sec * FPS)
    for i in range(n):
        a = 1.0
        if fade_in and i < 10:
            a = i / 10
        if fade_out and i > n - 10:
            a = (n - i) / 10
        img = QImage(W, H, QImage.Format_RGB888)
        img.fill(QColor("#dcdcff"))
        p = QPainter(img)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setOpacity(a)
        s = 560
        p.drawPixmap(QRectF((W - s) / 2, 60, s, s), logo, QRectF(logo.rect()))
        y = 650
        for text, size, bold, color in lines:
            f = QFont("Segoe UI", 1)
            f.setPixelSize(size)
            f.setBold(bold)
            p.setFont(f)
            p.setPen(QColor(color))
            p.drawText(QRectF(0, y, W, size * 1.5), Qt.AlignHCenter | Qt.AlignVCenter, text)
            y += size * 1.6
        p.end()
        rec.ff.stdin.write(Recorder._packed(img))
        rec.frames += 1


def fit_zoom(v, wanted=1.5):
    """Use 150% zoom, or less if the page would not fit the view's width."""
    v.fit_width()
    if v.zoom > wanted:
        v.set_zoom(wanted)
    v.horizontalScrollBar().setValue(0)


def main():
    # predictable settings for the recording
    win = MainWindow()
    win.settings.setValue("latex/format", 1)       # copy as \[ ... \]
    win.tools.author = "Yulun"
    dpr = win.devicePixelRatioF() or 1.0
    win.nav_dock.hide()
    win.comments_dock.show()
    win.comments.setMinimumWidth(260)
    # window size in logical pixels so that it renders at exactly 1920x1080:
    # 1280x720 on a 150% display, 1536x864 at 125% (the cloud recording), ...
    dpr = app.primaryScreen().devicePixelRatio() or 1.0
    win.resize(int(W / dpr), int(H / dpr))
    win.move(-4000, -3000)                          # off-screen: nothing pops up on the desktop
    win.show()
    app.processEvents()
    win.open(PDF)
    for _ in range(10):
        app.processEvents()
    v = win.view
    doc = win.doc

    # dialogs that would block (exec) are shown non-modally and driven here
    dialogs = {}
    LX.LatexDialog.exec = lambda self: (dialogs.__setitem__("latex", self), self.show(),
                                        self.move(win.mapToGlobal(QPoint(300, 70))))[-1]

    rec = Recorder(win)
    win.latex.start()  # warm up the equation reader off-camera

    pno = 8
    pt = doc.text(pno)
    SECOND_START = "with \u03f5 the efficiency" if "with \u03f5 the efficiency" in \
        "".join(c.c for c in pt.chars) else "with"

    s = "".join(c.c for c in pt.chars)

    def eq_by_number(label):
        """Bounding box of the display equation numbered `label`."""
        i = s.find(label)
        num = pt.chars[i]
        cands = [c for c in pt.chars if c.math and abs(c.oy - num.oy) < 4 and c.x1 < num.x0 - 30]
        cands.sort(key=lambda c: c.x0)
        seed = cands[len(cands) // 3]
        return pt.equation_rect(seed.cx, seed.cy)

    def span(text, start_at=0):
        i = s.find(text, start_at)
        assert i >= 0, text
        return pt.chars[i], pt.chars[i + len(text) - 1]

    # ---------------------------------------------------------- title
    card(rec, 3.0, [("PDF For Physicists", 64, True, "#1b1b2e"),
                    ("A free PDF reader that understands equations · Windows and Linux", 34, False, "#33335a")],
         fade_out=True)

    # ---------------------------------------------------------- scene 1: underline
    fit_zoom(v)
    v.goto_page(pno, y_pt=40)
    rec.frame(3)
    rec.say("Underlines and highlights stay perfectly straight",
            "Unlike most PDF readers, they don't zigzag around inline math like  g_V = ½ + 2 sin²θ_W")
    rec.pick_tool("underline")
    a, _ = span("where gV")
    _, b = span("rate is then")
    rec.move(QPointF(rec.page_pt(pno, a.x0 + 1, (a.y0 + a.y1) / 2)), 0.6)
    rec.drag(rec.page_pt(pno, b.x1 - 1, (b.y0 + b.y1) / 2), 1.6)
    rec.hold(0.4)
    a, _ = span(SECOND_START)
    _, b = span("now given by")
    rec.move(rec.page_pt(pno, a.x0 + 1, (a.y0 + a.y1) / 2), 0.7)
    rec.drag(rec.page_pt(pno, b.x1 - 1, (b.y0 + b.y1) / 2), 2.0)
    rec.hold(0.4)
    rec.pick_tool("highlight", 0.5)
    a, _ = span("We will also assess")
    _, b = span("factor manifest.")
    rec.move(rec.page_pt(pno, a.x0 + 1, (a.y0 + a.y1) / 2), 0.5)
    rec.drag(rec.page_pt(pno, b.x1 - 1, (b.y0 + b.y1) / 2), 1.2)
    rec.hold(0.3)
    # zoom in on the inline fraction to show it's one clean line
    g, _ = span("gV = 1")
    rec.poster_at = rec.frames + int(1.6 * FPS)
    rec.zoom_to(4.0, (pno, g.x0 + 40, g.y1), 1.0)
    rec.hold(1.0)
    rec.zoom_to(1.5, (pno, g.x0 + 40, g.y1), 0.7)

    # ---------------------------------------------------------- scene 2: LaTeX
    rec.say("Copy any equation as LaTeX", "click an equation; it is read on your PC, no internet needed")
    failed = []
    win.latex.failed.connect(failed.append)
    t_wait = time.time()
    while not win.latex.is_ready:   # off-camera wait if the model is still loading
        app.processEvents()
        time.sleep(0.05)
        if failed or time.time() - t_wait > 180:
            print("equation reader did not start:", failed or "timeout", flush=True)
            win.latex.stop()
            win.latex.start()
            failed.clear()
            t_wait = time.time()
    rec.pick_tool("latex")
    eq = eq_by_number("(2.15)")
    rec.move(rec.page_pt(pno, eq.x0 + eq.width * 0.3, eq.y0 + eq.height * 0.55), 0.9)
    rec.hold(0.7)
    rec.click()
    dlg = dialogs.get("latex")
    t0 = time.time()
    shown = 0
    while dlg is not None and not dlg.copy_btn.isEnabled() and time.time() - t0 < 120:
        if shown < int(0.8 * FPS):
            rec.frame()
            shown += 1
        else:
            app.processEvents()
            time.sleep(0.03)
    rec.hold(1.4)
    btn = dlg.copy_btn
    rec.move(QPointF(btn.mapToGlobal(btn.rect().center()) - win.mapToGlobal(QPoint(0, 0))), 0.7)
    rec.pressed = True
    rec.frame(3)
    rec.pressed = False
    dlg.copy()
    copied = QGuiApplication.clipboard().text().replace("\n", " ")
    rec.say("Copied to the clipboard", copied if len(copied) < 80 else copied[:77] + "…")
    rec.hold(1.6)

    # ---------------------------------------------------------- scene 3: annotate
    rec.say("Draw and comment with mouse, touch or stylus")
    # circle equation (2.17)
    eq2 = eq_by_number("(2.17)")
    cx, cy = (eq2.x0 + eq2.x1) / 2, (eq2.y0 + eq2.y1) / 2
    rx, ry = eq2.width / 2 + 14, eq2.height / 2 + 9
    v.goto_page(pno, y_pt=max(0, eq2.y0 - 260))
    rec.frame(2)
    rec.pick_tool("pen")

    def ellipse(t):
        ang = -2.2 + t * 2 * math.pi * 1.04
        wob = 1 + 0.025 * math.sin(t * 17)
        return rec.page_pt(pno, cx + rx * wob * math.cos(ang), cy + ry * wob * math.sin(ang))

    rec.move(ellipse(0), 0.6)
    rec.drag(None, 1.6, path=ellipse)
    rec.pick_tool("arrow")
    rec.move(rec.page_pt(pno, eq2.x1 + 70, eq2.y0 - 40), 0.6)
    rec.drag(rec.page_pt(pno, eq2.x1 + 18, eq2.y0 + 2), 0.6)
    rec.pick_tool("highlight")
    a, _ = span("magnetic moment of the neutrinos")
    _, b = span("magnetic moment of the neutrinos")
    rec.move(rec.page_pt(pno, a.x0 + 1, a.cy), 0.6)
    rec.drag(rec.page_pt(pno, b.x1 - 1, b.cy), 0.9)
    rec.pick_tool("note")
    note_at = (eq2.x1 + 76, eq2.y0 - 52)
    rec.move(rec.page_pt(pno, *note_at), 0.6)
    # the Note tool asks for the comment in a dialog; answer it automatically
    from PySide6.QtWidgets import QInputDialog
    QInputDialog.getMultiLineText = staticmethod(lambda *a, **k: ("Compare with the CONUS+ fit", True))
    rec.click()
    win.comments.refresh()
    rec.say("Every note is listed in the Comments panel")
    rec.hold(1.2)

    # ---------------------------------------------------------- scene 4: edit
    rec.say("Edit the PDF's own text", "in the document's original font")
    i = s.find("enhanced at low recoil energies")
    line = pt.lines[pt.chars[i].line]
    new_text = "enhanced at low recoil energies, where the Ge quenching-factor uncertainties dominate."

    def run_edit(dlg):
        dlg.show()
        dlg.move(win.mapToGlobal(QPoint(260, 200)))
        rec.hold(0.8)
        old = dlg.line.text()
        keep = len("enhanced at low recoil energies, where ")
        for k in range(len(old), keep, -2):
            dlg.line.setText(old[:k])
            rec.frame()
        for k in range(keep, len(new_text) + 1, 2):
            dlg.line.setText(new_text[:k])
            rec.frame()
        dlg.line.setText(new_text)
        rec.hold(0.6)
        dlg.hide()
        return QDialog.Accepted

    E.EditTextDialog.exec = run_edit
    keep = len("enhanced at low recoil energies, where ")
    ink = [ch for ch in line if ch.c.strip()]
    clip = pymupdf.Rect(min(ch.x0 for ch in ink) - 6, min(ch.y0 for ch in ink) - 5,
                        max(ch.x1 for ch in ink) + 6, max(ch.y1 for ch in ink) + 5)

    def snapshot(changed_from_x, tint):
        pm = doc.page(pno).get_pixmap(clip=clip, dpi=300, alpha=False)
        img = QImage(pm.samples, pm.width, pm.height, pm.stride, QImage.Format_RGB888).copy()
        q = QPainter(img)
        q.setCompositionMode(QPainter.CompositionMode_Multiply)
        sc = pm.width / clip.width
        q.fillRect(QRectF((changed_from_x - clip.x0) * sc, 0, (clip.x1 - changed_from_x) * sc,
                          pm.height), QColor(tint))
        q.end()
        return img

    before = snapshot(line[keep].x0 - 1, "#ffd7d4")
    rec.pick_tool("edittext")
    c = line[3]
    rec.move(rec.page_pt(pno, c.cx, c.cy), 0.7)
    rec.click()
    keep_ink = len("enhanced at low recoil energies, where ".replace(" ", ""))
    new_line = sorted((ch for ch in doc.text(pno).chars
                       if ch.c.strip() and clip.y0 < ch.oy < clip.y1 + 2), key=lambda ch: ch.x0)
    start_x = new_line[keep_ink].x0 - 1 if len(new_line) > keep_ink else clip.x0
    after = snapshot(start_x, "#d3f5d9")
    rec.say("Edit the PDF's own text", "same font, same place: only the words you change")
    rec.overlay = (before, after)
    rec.hold(3.0)
    rec.overlay = None
    rec.frame()

    # ---------------------------------------------------------- scene 5: links
    rec.say("Checking a reference?", "click a citation to see it in the bibliography")
    rec.pick_tool("select")
    v._flash_timer.setInterval(60000)      # keep the marks visible while recording
    i = s.find("[56")
    link = pt.chars[i + 1]
    rec.move(rec.page_pt(pno, link.cx, link.cy), 0.8)
    rec.hold(0.4)
    rec.click()
    rec.hold(1.6)
    rec.say("…then jump right back to where you were reading",
            "Alt+← or the Back button returns to your spot, and marks the line you left")
    back_btn = [t for t in win.findChildren(QToolBar) if t.objectName() == "filetb"][0] \
        .widgetForAction(win.a_back)
    rec.move(QPointF(back_btn.mapTo(win, back_btn.rect().center())), 0.8)
    rec.click()
    if v.back_stack:
        v.back()
    rec.move(rec.page_pt(pno, link.cx + 40, link.cy + 30), 0.6)
    rec.hold(2.2)
    v._end_flash()

    # ---------------------------------------------------------- scene 6: scans
    import shutil
    import tempfile
    pack = tempfile.mkdtemp(prefix="pfp_demo_")
    scan_named = os.path.join(pack, "Scanned notes.pdf")
    paper_named = os.path.join(pack, "Li, Herrera, Huber - JHEP 2025.pdf")
    cover_named = os.path.join(pack, "Cover.pdf")
    shutil.copy(SCAN, scan_named)
    shutil.copy(PDF, paper_named)
    shutil.copy(COVER, cover_named)
    rec.say("Scanned photocopy? Make its text copyable", "offline text recognition (English and Chinese)")
    doc.dirty = False
    win.open(scan_named)
    for _ in range(20):
        app.processEvents()
    win._check_scanned()
    v = win.view
    doc = win.doc
    fit_zoom(v)
    v.goto_page(2, y_pt=250)
    rec.hold(1.4)                      # the yellow "looks like a scan" bar
    win.ocr_pages([2])
    shown = 0
    while win._ocr is not None:
        if shown < int(1.2 * FPS):
            rec.frame()
            shown += 1
        else:
            app.processEvents()
            time.sleep(0.03)
    rec.frame(3)
    pt2 = doc.text(2)
    s2 = "".join(c.c for c in pt2.chars)
    i = s2.find("A standard example")
    j = s2.find("suppressed in", i) + len("suppressed in") - 1
    a, b = pt2.chars[i], pt2.chars[j]
    win._set_tool("select")
    rec.move(QPointF(rec.page_pt(2, a.x0 + 1, (a.y0 + a.y1) / 2)), 0.6)
    rec.drag(rec.page_pt(2, b.x1 - 1, (b.y0 + b.y1) / 2), 1.0)
    v.copy()
    copied_scan = " ".join(QGuiApplication.clipboard().text().split())
    rec.say("Copied from the scan", "“" + (copied_scan[:66] + "…" if len(copied_scan) > 66 else copied_scan) + "”")
    rec.hold(1.6)

    # ---------------------------------------------------------- scene 7: combine
    from pdfstudio import combine as CB
    doc.dirty = False

    def run_combine(dlg):
        dlg.show()
        dlg.move(win.mapToGlobal(QPoint(330, 110)))
        rec.hold(0.6)
        for path in (cover_named, paper_named):          # "Add files…"
            btn = dlg.btn_add
            rec.move(QPointF(btn.mapToGlobal(btn.rect().center()) - win.mapToGlobal(QPoint(0, 0))), 0.4)
            rec.pressed = True
            rec.frame(2)
            rec.pressed = False
            dlg._add_path(path)
            dlg._update()
            rec.hold(0.4)

        def press_up(row):
            dlg.list.clearSelection()
            dlg.list.item(row).setSelected(True)
            rec.hold(0.3)
            btn = dlg.btn_up
            rec.move(QPointF(btn.mapToGlobal(btn.rect().center()) - win.mapToGlobal(QPoint(0, 0))), 0.4)
            rec.pressed = True
            rec.frame(2)
            rec.pressed = False
            dlg.move_rows(-1)
            rec.hold(0.4)
        press_up(1)          # Cover to the top
        press_up(2)          # the paper before the scanned notes
        btn = dlg.ok
        rec.move(QPointF(btn.mapToGlobal(btn.rect().center()) - win.mapToGlobal(QPoint(0, 0))), 0.5)
        rec.pressed = True
        rec.frame(3)
        rec.pressed = False
        dlg.hide()
        return QDialog.Accepted

    CB.CombineDialog.exec = run_combine
    rec.say("Combine PDFs into one", "pick the files and set the order; each file becomes a bookmark")
    win.combine_pdfs()
    for _ in range(10):
        app.processEvents()
    rec.hold(1.2)
    # jump to the scanned notes through their bookmark
    toc = win.toc
    target = None
    for i in range(toc.topLevelItemCount()):
        if toc.topLevelItem(i).text(0).startswith("Scanned"):
            target = toc.topLevelItem(i)
    if target is not None:
        r = toc.visualItemRect(target)
        rec.move(QPointF(toc.viewport().mapTo(win, r.center())), 0.7)
        rec.pressed = True
        rec.frame(2)
        rec.pressed = False
        toc.setCurrentItem(target)
        toc._clicked(target, 0)
    rec.say("One new PDF, with a bookmark for each file", "save it wherever you like")
    rec.hold(1.8)
    rec.hide_caption()
    rec.hold(0.3)

    # ---------------------------------------------------------- end
    card(rec, 3.6, [("PDF For Physicists", 60, True, "#1b1b2e"),
                    ("Free for Windows and Linux  ·  yunyu97.github.io", 34, False, "#33335a"),
                    ("Demo paper: Y. Li, G. Herrera, P. Huber, JHEP 11 (2025) 022 (CC BY 4.0)",
                     22, False, "#55557a")], fade_out=True)
    rec.close()
    print("frames", rec.frames, "seconds", rec.frames / FPS, flush=True)
    if win.doc:
        win.doc.dirty = False      # the combined document is new and unsaved
    doc.dirty = False
    win.latex.stop()
    win.close()


if __name__ == "__main__":
    main()
