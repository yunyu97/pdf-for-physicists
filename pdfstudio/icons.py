"""Tool icons drawn with QPainter (no image files needed)."""
from __future__ import annotations

import math
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

INK = QColor("#3b3f46")
ACCENT = QColor("#2f6fdb")


ASSETS = __import__("os").path.join(__import__("os").path.dirname(__file__), "assets")


def asset(name: str) -> str:
    return __import__("os").path.join(ASSETS, name)


@lru_cache(maxsize=None)
def tool_icon(name: str) -> QIcon:
    if name == "app":
        # small sizes: just "PDF"; large sizes: the full logo
        icon = QIcon()
        small, big = QPixmap(asset("icon_small.png")), QPixmap(asset("logo.png"))
        for s in (16, 24, 32, 48, 64):
            icon.addPixmap(small.scaled(s, s, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        for s in (128, 256):
            icon.addPixmap(big.scaled(s, s, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        return icon
    icon = QIcon()
    for s in (24, 48):
        icon.addPixmap(_draw(name, s))
    return icon


def _draw(name, S):
    pm = QPixmap(S, S)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(S / 24, S / 24)
    pen = QPen(INK, 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)

    def text(t, size=11, bold=True, color=INK, y=16):
        f = QFont("Segoe UI", 1)
        f.setPixelSize(size)
        f.setBold(bold)
        p.setFont(f)
        p.setPen(color)
        p.drawText(QRectF(0, y - 13, 24, 15), Qt.AlignHCenter | Qt.AlignBottom, t)
        p.setPen(pen)

    if name == "select":
        path = QPainterPath(QPointF(6, 3))
        for x, y in ((6, 19), (10, 15), (13, 21), (15.5, 20), (12.5, 14), (18, 14)):
            path.lineTo(x, y)
        path.closeSubpath()
        p.setBrush(QColor("white"))
        p.drawPath(path)
    elif name == "hand":
        p.drawRoundedRect(QRectF(6, 10, 12, 10), 4, 4)
        for x in (7.5, 10.5, 13.5, 16.5):
            p.drawLine(QPointF(x, 10), QPointF(x, 5 if x in (10.5, 13.5) else 7))
    elif name == "highlight":
        p.fillRect(QRectF(2, 7, 20, 11), QColor("#ffe14d"))
        text("ab", 12)
    elif name == "underline":
        text("ab", 12, y=14)
        p.setPen(QPen(QColor("#e0201b"), 2))
        p.drawLine(QPointF(4, 19), QPointF(20, 19))
    elif name == "strikeout":
        text("ab", 12)
        p.setPen(QPen(QColor("#e0201b"), 2))
        p.drawLine(QPointF(4, 11.5), QPointF(20, 11.5))
    elif name == "note":
        p.setBrush(QColor("#ffd42a"))
        path = QPainterPath(QPointF(4, 4))
        path.lineTo(20, 4)
        path.lineTo(20, 15)
        path.lineTo(12, 15)
        path.lineTo(7, 20)
        path.lineTo(7, 15)
        path.lineTo(4, 15)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "textbox":
        p.setPen(QPen(INK, 1, Qt.DashLine))
        p.drawRect(QRectF(2.5, 4.5, 19, 15))
        p.setPen(pen)
        text("T", 13)
    elif name in ("pen", "marker"):
        c = ACCENT if name == "pen" else QColor("#e0b800")
        path = QPainterPath(QPointF(3, 18))
        path.cubicTo(7, 8, 11, 22, 15, 12)
        path.cubicTo(17, 7, 19, 9, 21, 6)
        p.setPen(QPen(c, 2.0 if name == "pen" else 4.5, Qt.SolidLine, Qt.RoundCap))
        p.drawPath(path)
    elif name == "line":
        p.drawLine(QPointF(4, 20), QPointF(20, 4))
    elif name == "arrow":
        p.drawLine(QPointF(4, 20), QPointF(20, 4))
        p.drawLine(QPointF(20, 4), QPointF(13, 5.5))
        p.drawLine(QPointF(20, 4), QPointF(18.5, 11))
    elif name == "rect":
        p.drawRect(QRectF(4, 6, 16, 12))
    elif name == "ellipse":
        p.drawEllipse(QRectF(3, 6, 18, 12))
    elif name == "eraser":
        p.save()
        p.translate(12, 12)
        p.rotate(-40)
        p.setBrush(QColor("#f2a0a0"))
        p.drawRoundedRect(QRectF(-8, -4.5, 16, 9), 2, 2)
        p.drawLine(QPointF(-1, -4.5), QPointF(-1, 4.5))
        p.restore()
    elif name == "latex":
        f = QFont("Cambria Math", 1)
        f.setPixelSize(15)
        f.setItalic(True)
        p.setFont(f)
        p.setPen(QColor("#6a3cdc"))
        p.drawText(QRectF(0, 0, 24, 24), Qt.AlignCenter, "∑x")
    elif name == "edittext":
        text("A", 13, y=17)
        p.setPen(QPen(ACCENT, 1.6))
        p.drawLine(QPointF(17, 5), QPointF(17, 20))
        p.drawLine(QPointF(15, 5), QPointF(19, 5))
        p.drawLine(QPointF(15, 20), QPointF(19, 20))
    elif name == "open":
        p.setBrush(QColor("#f5c55b"))
        p.drawRoundedRect(QRectF(3, 6, 18, 13), 2, 2)
        p.drawLine(QPointF(3, 9), QPointF(10, 9))
    elif name == "save":
        p.setBrush(QColor("#d9e6fb"))
        p.drawRoundedRect(QRectF(4, 4, 16, 16), 2, 2)
        p.drawRect(QRectF(8, 4, 8, 5))
        p.drawRect(QRectF(7, 13, 10, 7))
    elif name in ("undo", "redo"):
        if name == "redo":
            p.translate(24, 0)
            p.scale(-1, 1)
        path = QPainterPath(QPointF(6, 10))
        path.cubicTo(10, 5, 19, 6, 19, 13)
        path.cubicTo(19, 17, 16, 19, 13, 19)
        p.drawPath(path)
        p.drawLine(QPointF(6, 10), QPointF(6, 4.5))
        p.drawLine(QPointF(6, 10), QPointF(11.5, 10))
    elif name == "print":
        p.setBrush(QColor("white"))
        p.drawRect(QRectF(7, 3, 10, 6))              # paper going in
        p.setBrush(QColor("#d9e6fb"))
        p.drawRoundedRect(QRectF(3, 9, 18, 8), 2, 2)  # printer body
        p.setBrush(QColor("white"))
        p.drawRect(QRectF(7, 14, 10, 7))             # printed sheet
        p.drawLine(QPointF(9, 17), QPointF(15, 17))
    elif name in ("back", "forward"):
        if name == "forward":
            p.translate(24, 0)
            p.scale(-1, 1)
        p.drawLine(QPointF(5, 12), QPointF(19, 12))
        p.drawLine(QPointF(5, 12), QPointF(11, 6))
        p.drawLine(QPointF(5, 12), QPointF(11, 18))
    elif name in ("zoomin", "zoomout"):
        p.drawEllipse(QRectF(4, 4, 12, 12))
        p.drawLine(QPointF(14.5, 14.5), QPointF(20, 20))
        p.drawLine(QPointF(7, 10), QPointF(13, 10))
        if name == "zoomin":
            p.drawLine(QPointF(10, 7), QPointF(10, 13))
    elif name == "app":
        p.setBrush(QColor("white"))
        p.drawRoundedRect(QRectF(4, 2, 16, 20), 2, 2)
        p.setPen(QPen(QColor("#e0201b"), 1.6))
        p.drawLine(QPointF(7, 15), QPointF(17, 15))
        p.setPen(QPen(INK, 1))
        for y in (6, 9, 12):
            p.drawLine(QPointF(7, y), QPointF(17, y))
        p.setPen(QPen(ACCENT, 1.8, Qt.SolidLine, Qt.RoundCap))
        path = QPainterPath(QPointF(7, 19.5))
        path.cubicTo(10, 17, 13, 21, 17, 18)
        p.drawPath(path)
    p.end()
    return pm
