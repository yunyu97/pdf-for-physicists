"""Continuous-scroll page view and all interactive tools."""
from __future__ import annotations

import math
import time

import pymupdf
from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QCursor, QGuiApplication, QImage, QKeySequence,
                           QPainter, QPainterPath, QPen, QPixmap, QBrush, QPointingDevice)
from PySide6.QtWidgets import (QInputDialog, QMenu, QMessageBox, QScrollArea, QToolTip,
                               QWidget)

from . import annots as A
from . import links as L
from .docmodel import PdfDoc

PAGE_GAP = 14

TOOLS = {
    # name: (label, shortcut, tooltip)
    "select": ("Select", "V", "Select text and annotations; drag an annotation to move it"),
    "hand": ("Hand", "Space", "Pan the page (or hold Space)"),
    "highlight": ("Highlight", "H", "Highlight text"),
    "underline": ("Underline", "U", "Underline text with a straight line"),
    "strikeout": ("Strike", "K", "Strike out text"),
    "note": ("Note", "N", "Add a sticky-note comment"),
    "textbox": ("Text", "T", "Add a text box"),
    "pen": ("Pen", "P", "Draw freehand (mouse, touch or stylus)"),
    "marker": ("Marker", "M", "Freehand highlighter"),
    "line": ("Line", "L", "Straight line (Shift: snap to 45°)"),
    "arrow": ("Arrow", "A", "Arrow (Shift: snap to 45°)"),
    "rect": ("Rect", "R", "Rectangle (Shift: square)"),
    "ellipse": ("Ellipse", "O", "Ellipse (Shift: circle)"),
    "eraser": ("Eraser", "E", "Erase drawings and shapes"),
    "latex": ("Equation→LaTeX", "X", "Click an equation (or drag a box) to copy it as LaTeX"),
    "edittext": ("Edit text", "Y", "Click a line of the PDF's text to edit it"),
}

DEFAULTS = {
    "highlight": ("#ffe14d", 1.0),
    "underline": ("#e0201b", 1.0),
    "strikeout": ("#e0201b", 1.0),
    "note": ("#ffd42a", 1.0),
    "textbox": ("#1a1a1a", 12.0),
    "pen": ("#1f5fd6", 1.5),
    "marker": ("#ffe14d", 12.0),
    "line": ("#e0201b", 1.5),
    "arrow": ("#e0201b", 1.5),
    "rect": ("#e0201b", 1.5),
    "ellipse": ("#e0201b", 1.5),
}


class ToolState:
    def __init__(self, settings):
        self.settings = settings
        self.tool = "select"
        self.author = settings.value("author", "") or _default_author()

    def color(self, tool=None) -> QColor:
        tool = tool or self.tool
        d = DEFAULTS.get(tool, ("#e0201b", 1.0))[0]
        return QColor(self.settings.value(f"tool/{tool}/color", d))

    def set_color(self, c: QColor, tool=None):
        self.settings.setValue(f"tool/{tool or self.tool}/color", c.name())

    def width(self, tool=None) -> float:
        tool = tool or self.tool
        d = DEFAULTS.get(tool, ("", 1.5))[1]
        return float(self.settings.value(f"tool/{tool}/width", d))

    def set_width(self, w, tool=None):
        self.settings.setValue(f"tool/{tool or self.tool}/width", float(w))

    def rgb(self, tool=None):
        c = self.color(tool)
        return (c.redF(), c.greenF(), c.blueF())


def _default_author():
    import getpass
    try:
        return getpass.getuser()
    except Exception:
        return "Me"


class PageWidget(QWidget):
    def __init__(self, view: "DocView", pno: int):
        super().__init__()
        self.view = view
        self.pno = pno
        self._pix: QPixmap | None = None
        self._pix_key = None
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_TabletTracking, True)
        self.setCursor(Qt.IBeamCursor)
        self.update_size()

    def update_size(self):
        r = self.view.doc.page(self.pno).rect
        z = self.view.zoom
        self.setFixedSize(int(r.width * z), int(r.height * z))

    def invalidate(self):
        self._pix = None
        self.update()

    def drop_cache(self):
        self._pix = None

    def _render(self):
        z = self.view.zoom
        dpr = self.devicePixelRatioF()
        key = (z, dpr)
        if self._pix is not None and self._pix_key == key:
            return self._pix
        page = self.view.doc.page(self.pno)
        pm = page.get_pixmap(matrix=pymupdf.Matrix(z * dpr, z * dpr), alpha=False, annots=True)
        img = QImage(pm.samples, pm.width, pm.height, pm.stride, QImage.Format_RGB888).copy()
        pix = QPixmap.fromImage(img)
        pix.setDevicePixelRatio(dpr)
        self._pix, self._pix_key = pix, key
        return pix

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.white)
        try:
            p.drawPixmap(0, 0, self._render())
        except Exception as e:  # damaged page: show the error instead of crashing
            p.drawText(self.rect(), Qt.AlignCenter, f"Cannot render page: {e}")
        p.setRenderHint(QPainter.Antialiasing)
        self.view.paint_overlay(self, p)
        p.end()

    # events are handled by the view so tools can span pages
    def mousePressEvent(self, e):
        self.view.on_mouse(self, "press", e)

    def mouseMoveEvent(self, e):
        self.view.on_mouse(self, "move", e)

    def mouseReleaseEvent(self, e):
        self.view.on_mouse(self, "release", e)

    def mouseDoubleClickEvent(self, e):
        self.view.on_mouse(self, "double", e)

    def tabletEvent(self, e):
        self.view.on_tablet(self, e)

    def contextMenuEvent(self, e):
        self.view.on_context(self, e)


class DocView(QScrollArea):
    pageChanged = Signal(int)
    status = Signal(str)
    annotSelected = Signal(int, int)       # pno, xref (-1 when cleared)
    latexRequested = Signal(int, object)   # pno, display Rect
    linkActivated = Signal(object)         # links.Target (web or file)
    historyChanged = Signal()
    editTextRequested = Signal(int, object, object)  # pno, line chars, point
    toolChangeRequested = Signal(str)

    def __init__(self, doc: PdfDoc, tools: ToolState, parent=None):
        super().__init__(parent)
        self.doc = doc
        self.tools = tools
        self.zoom = 1.5
        self.setWidgetResizable(False)
        self.setAlignment(Qt.AlignHCenter)
        self.setBackgroundRole(self.backgroundRole())
        self.setStyleSheet("QScrollArea { background: #5a5d63; } #pagecontainer { background: #5a5d63; }")
        self.container = QWidget()
        self.container.setObjectName("pagecontainer")
        # Pages are placed by _relayout(), not by a QVBoxLayout: Qt's box layouts
        # cap their total size at 524,287 px and silently squeeze (overlap) the
        # pages of long books at high zoom.
        self.setWidget(self.container)
        self.pages: list[PageWidget] = []
        self._build_pages()

        # interaction state
        self.sel_pno = -1
        self.sel_chars = []
        self.sel_annot: tuple[int, int] | None = None  # (pno, xref)
        self.drag = None          # dict describing the current gesture
        self.search_hits: list[tuple[int, list]] = []
        self.search_idx = -1
        self.eq_hover: tuple[int, pymupdf.Rect] | None = None
        self._tablet_active = False
        self._space_pan = False
        self._last_eq_check = 0.0
        # links and navigation history
        self._links: dict[int, list] = {}
        self._link_press = None
        self._hover_link = None
        # history entries: (page, y at the top of the view, place to mark or None)
        self.back_stack: list[tuple] = []
        self.fwd_stack: list[tuple] = []
        self.flash = None
        self._flash_timer = QTimer(self, singleShot=True, interval=2500, timeout=self._end_flash)

        self.verticalScrollBar().valueChanged.connect(self._on_scroll)
        doc.changed.connect(self.on_doc_changed)
        self._evict_timer = QTimer(self, singleShot=True, interval=300, timeout=self._evict)

    # ------------------------------------------------------------ layout
    def _build_pages(self):
        for w in self.pages:
            w.setParent(None)
            w.deleteLater()
        self._total_pt = None
        self.pages = [PageWidget(self, i) for i in range(self.doc.page_count)]
        for w in self.pages:
            w.setParent(self.container)
            w.show()
        self._relayout()

    def _relayout(self):
        """Stack the pages vertically, centred, with PAGE_GAP between them."""
        if not self.pages:
            self.container.setFixedSize(1, 1)
            return
        maxw = max(w.width() for w in self.pages)
        y = PAGE_GAP
        for w in self.pages:
            w.move(PAGE_GAP + (maxw - w.width()) // 2, y)
            y += w.height() + PAGE_GAP
        self.container.setFixedSize(maxw + 2 * PAGE_GAP, y)

    def max_zoom(self):
        """Largest zoom whose total height Qt can still place (~16.7 M px)."""
        if getattr(self, "_total_pt", None) is None:
            self._total_pt = sum(self.doc.page(i).rect.height for i in range(self.doc.page_count)) or 1
        total_pt = self._total_pt
        gaps = PAGE_GAP * (self.doc.page_count + 1)
        return max(0.25, (16_000_000 - gaps) / total_pt)

    def on_doc_changed(self, pages):
        self._links.clear()
        if pages is None:
            if any(e[0] >= self.doc.page_count for e in self.back_stack + self.fwd_stack):
                self.back_stack.clear()
                self.fwd_stack.clear()
                self.historyChanged.emit()
            cur = self.current_page()
            self._total_pt = None              # pages may have been rotated or resized
            if len(self.pages) != self.doc.page_count:
                self._build_pages()
            else:
                for w in self.pages:
                    w.update_size()
                    w.invalidate()
            self._relayout()
            self.sel_chars = []
            if self.sel_annot and not self._annot_exists(*self.sel_annot):
                self.set_selected_annot(None)
            self.search_hits = []
            self.goto_page(min(cur, self.doc.page_count - 1), keep_offset=True)
        else:
            for p in pages:
                if 0 <= p < len(self.pages):
                    self.pages[p].invalidate()
            if self.sel_annot and not self._annot_exists(*self.sel_annot):
                self.set_selected_annot(None)

    def _annot_exists(self, pno, xref):
        return pno < self.doc.page_count and A.annot_by_xref(self.doc.page(pno), xref) is not None

    def set_zoom(self, z, anchor: QPoint | None = None):
        limit = min(8.0, self.max_zoom())
        if z > limit + 1e-6:
            self.status.emit(f"Zoom is limited to {round(limit * 100)}% for a document this long")
        z = max(0.25, min(limit, z))
        if abs(z - self.zoom) < 1e-4:
            return
        vp = self.viewport()
        if anchor is None:
            anchor = QPoint(vp.width() // 2, vp.height() // 2)
        # remember which page point is under the anchor
        hit = self._page_at_viewport(anchor)
        self.zoom = z
        for w in self.pages:
            w.drop_cache()
            w.update_size()
        self._relayout()
        if hit:
            pno, pt = hit
            w = self.pages[pno]
            y = w.y() + pt[1] * z - anchor.y()
            x = w.x() + pt[0] * z - anchor.x()
            self.verticalScrollBar().setValue(int(y))
            self.horizontalScrollBar().setValue(int(x))
        self.status.emit(f"Zoom {round(z * 100)}%")

    def fit_width(self):
        if not self.pages:
            return
        r = self.doc.page(self.current_page()).rect
        avail = self.viewport().width() - 2 * PAGE_GAP - 4
        self.set_zoom(avail / r.width)

    def fit_page(self):
        if not self.pages:
            return
        r = self.doc.page(self.current_page()).rect
        aw = self.viewport().width() - 2 * PAGE_GAP
        ah = self.viewport().height() - 2 * PAGE_GAP
        self.set_zoom(min(aw / r.width, ah / r.height))
        self.goto_page(self.current_page())

    def _page_at_viewport(self, vpos: QPoint):
        cpos = self.container.mapFrom(self.viewport(), vpos)
        for w in self.pages:
            g = w.geometry()
            if g.top() - PAGE_GAP <= cpos.y() <= g.bottom() + PAGE_GAP:
                return w.pno, ((cpos.x() - g.x()) / self.zoom, (cpos.y() - g.y()) / self.zoom)
        return None

    def current_page(self):
        if not self.pages:
            return 0
        y = self.verticalScrollBar().value() + self.viewport().height() // 3
        for w in self.pages:
            if w.geometry().bottom() + PAGE_GAP >= y:
                return w.pno
        return len(self.pages) - 1

    def goto_page(self, pno, keep_offset=False, y_pt=None):
        if not self.pages:
            return
        pno = max(0, min(pno, len(self.pages) - 1))
        w = self.pages[pno]
        y = w.y() - PAGE_GAP // 2
        if y_pt is not None:
            y = w.y() + int(y_pt * self.zoom) - 40
        if not keep_offset:
            self.verticalScrollBar().setValue(y)

    # ------------------------------------------------------------ history
    def position(self):
        """(page, y in points) at the top of the viewport."""
        y = self.verticalScrollBar().value()
        for w in self.pages:
            if w.geometry().bottom() + PAGE_GAP >= y:
                return w.pno, max(0.0, (y - w.y()) / self.zoom)
        return max(0, len(self.pages) - 1), 0.0

    def _show_position(self, pno, y_pt):
        w = self.pages[max(0, min(pno, len(self.pages) - 1))]
        self.verticalScrollBar().setValue(int(w.y() + y_pt * self.zoom))

    def jump(self, pno, y_pt=None, mark=None):
        """Go to a place in the document, remembering where we were.

        mark: (page, y) of what you were reading (e.g. the citation you
        clicked); going Back returns there and marks it briefly.
        """
        if not self.pages:
            return
        pno = max(0, min(pno, len(self.pages) - 1))
        here = self.position()
        self.back_stack.append((here[0], here[1], mark))
        del self.back_stack[:-100]
        self.fwd_stack.clear()
        self.goto_page(pno, y_pt=y_pt)
        self._flash_at(pno, y_pt)
        self.historyChanged.emit()

    def _flash_at(self, pno, y_pt):
        if 0 <= pno < len(self.pages):
            old = self.flash
            self.flash = (pno, y_pt)
            self._flash_timer.start()
            self.pages[pno].update()
            if old and old[0] != pno and old[0] < len(self.pages):
                self.pages[old[0]].update()

    def back(self):
        if self.back_stack:
            pno, y, mark = self.back_stack.pop()
            here = self.position()
            self.fwd_stack.append((here[0], here[1], None))
            self._show_position(pno, y)
            if mark:
                self._flash_at(*mark)
            self.historyChanged.emit()

    def forward(self):
        if self.fwd_stack:
            pno, y, mark = self.fwd_stack.pop()
            here = self.position()
            self.back_stack.append((here[0], here[1], None))
            self._show_position(pno, y)
            self.historyChanged.emit()

    def _end_flash(self):
        if self.flash and self.flash[0] < len(self.pages):
            p = self.flash[0]
            self.flash = None
            self.pages[p].update()
        self.flash = None

    # ------------------------------------------------------------ links
    def links_on(self, pno):
        if pno not in self._links:
            self._links[pno] = L.page_links(self.doc, pno)
        return self._links[pno]

    def link_at(self, pno, p):
        x, y = p
        for r, lk in self.links_on(pno):
            if r.x0 - 1 <= x <= r.x1 + 1 and r.y0 - 1 <= y <= r.y1 + 1:
                return lk
        return None

    def follow(self, link, src_pno=None):
        t = L.resolve(self.doc, link)
        if t.kind == "page":
            mark = None
            if src_pno is not None:
                for r, lk in self.links_on(src_pno):
                    if lk is link:
                        mark = (src_pno, max(0.0, r.y0 - 3))
                        break
            self.jump(t.page, t.y, mark)
            self.status.emit(t.describe())
        elif t.kind in ("web", "file"):
            self.linkActivated.emit(t)
        else:
            self.status.emit("This link has no target")

    def scroll_to_rect(self, pno, rect: pymupdf.Rect):
        w = self.pages[pno]
        y = w.y() + rect.y0 * self.zoom
        vb = self.verticalScrollBar()
        if not (vb.value() + 30 < y < vb.value() + self.viewport().height() - 60):
            vb.setValue(int(y - self.viewport().height() / 3))
        x = w.x() + rect.x0 * self.zoom
        hb = self.horizontalScrollBar()
        if not (hb.value() < x < hb.value() + self.viewport().width() - 40):
            hb.setValue(int(x - 40))

    def _on_scroll(self, _):
        self.pageChanged.emit(self.current_page())
        self._evict_timer.start()

    def _evict(self):
        cur = self.current_page()
        for w in self.pages:
            if abs(w.pno - cur) > 4:
                w.drop_cache()

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            steps = e.angleDelta().y() / 120
            self.set_zoom(self.zoom * (1.12 ** steps), e.position().toPoint())
            e.accept()
            return
        super().wheelEvent(e)

    # ------------------------------------------------------------ helpers
    def pt(self, e):
        pos = e.position()
        return (pos.x() / self.zoom, pos.y() / self.zoom)

    def tol(self):
        return 4 / self.zoom

    def clear_text_selection(self):
        if self.sel_chars:
            p = self.sel_pno
            self.sel_chars = []
            if 0 <= p < len(self.pages):
                self.pages[p].update()

    def set_selected_annot(self, sel):
        old = self.sel_annot
        self.sel_annot = sel
        for s in (old, sel):
            if s and s[0] < len(self.pages):
                self.pages[s[0]].update()
        self.annotSelected.emit(sel[0] if sel else -1, sel[1] if sel else -1)

    def selected_text(self):
        if not self.sel_chars:
            return ""
        return self.doc.text(self.sel_pno).text_of(self.sel_chars)

    def copy(self):
        t = self.selected_text()
        if t:
            QGuiApplication.clipboard().setText(t)
            self.status.emit(f"Copied {len(t)} characters")

    def select_all_on_page(self):
        pno = self.current_page()
        self.sel_pno = pno
        self.sel_chars = list(self.doc.text(pno).chars)
        self.pages[pno].update()

    def mark_selection(self, kind):
        if not self.sel_chars:
            return
        A.add_markup(self.doc, self.sel_pno, kind, self.sel_chars, self.tools.rgb(kind),
                     self.tools.author)
        self.clear_text_selection()

    def delete_selected_annot(self):
        if self.sel_annot:
            pno, xref = self.sel_annot
            self.set_selected_annot(None)
            A.delete_annots(self.doc, pno, [xref])

    def tool_cursor(self):
        t = self.tools.tool
        return {
            "select": Qt.IBeamCursor, "hand": Qt.OpenHandCursor, "highlight": Qt.IBeamCursor,
            "underline": Qt.IBeamCursor, "strikeout": Qt.IBeamCursor, "note": Qt.PointingHandCursor,
            "textbox": Qt.CrossCursor, "pen": Qt.CrossCursor, "marker": Qt.CrossCursor,
            "line": Qt.CrossCursor, "arrow": Qt.CrossCursor, "rect": Qt.CrossCursor,
            "ellipse": Qt.CrossCursor, "eraser": Qt.PointingHandCursor, "latex": Qt.CrossCursor,
            "edittext": Qt.IBeamCursor,
        }.get(t, Qt.ArrowCursor)

    def set_cursor_for_tool(self):
        cur = self.tool_cursor()
        for w in self.pages:
            w.setCursor(cur)
        self.eq_hover = None
        self.drag = None
        for w in self.pages:
            w.update()

    # ------------------------------------------------------------ input
    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self._space_pan = True
            for w in self.pages:
                w.setCursor(Qt.OpenHandCursor)
            return
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.sel_annot:
            self.delete_selected_annot()
            return
        if e.key() == Qt.Key_Escape:
            self.clear_text_selection()
            self.set_selected_annot(None)
            self.drag = None
            return
        super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key_Space and not e.isAutoRepeat():
            self._space_pan = False
            self.set_cursor_for_tool()
            return
        super().keyReleaseEvent(e)

    def on_tablet(self, w: PageWidget, e):
        """Stylus input: pressure for pen; the eraser end erases."""
        t = self.tools.tool
        eraser_end = e.pointerType() == QPointingDevice.PointerType.Eraser
        if not (t in ("pen", "marker") or eraser_end):
            e.ignore()  # let Qt synthesize mouse events
            return
        et = e.type()
        kind = {QEvent.TabletPress: "press", QEvent.TabletMove: "move",
                QEvent.TabletRelease: "release"}.get(et)
        if kind is None:
            e.ignore()
            return
        e.accept()
        if kind == "press":
            self._tablet_active = True
        if kind == "move" and not self._tablet_active:
            return
        self._gesture(w, kind, self.pt(e), e.modifiers(), Qt.LeftButton,
                      pressure=e.pressure(), tool="eraser" if eraser_end else None)
        if kind == "release":
            self._tablet_active = False

    def on_mouse(self, w: PageWidget, kind, e):
        if self._tablet_active:
            return  # synthesized from the stylus we already handle
        if kind == "press":
            self.setFocus()
            if e.button() == Qt.BackButton:
                self.back()
                return
            if e.button() == Qt.ForwardButton:
                self.forward()
                return
        if e.button() == Qt.RightButton or (kind == "move" and e.buttons() & Qt.RightButton):
            return
        p = self.pt(e)
        ctrl = bool(e.modifiers() & Qt.ControlModifier)
        link_tools = ("select", "hand")
        # ---- links: click in Select/Hand, Ctrl+click in any tool
        if kind == "press" and e.button() == Qt.LeftButton:
            lk = self.link_at(w.pno, p)
            follow_ok = lk is not None and (ctrl or self.tools.tool in link_tools
                                            or self._space_pan)
            self._link_press = (w.pno, p, lk) if follow_ok else None
            if follow_ok and ctrl:
                return
        elif kind == "release" and self._link_press:
            pno0, p0, lk = self._link_press
            self._link_press = None
            if pno0 == w.pno and math.dist(p0, p) < 3 / self.zoom:
                self.drag = None
                self.clear_text_selection()
                self.follow(lk, w.pno)
                return
        elif kind == "move" and not e.buttons():
            lk = self.link_at(w.pno, p)
            show = lk is not None and (ctrl or self.tools.tool in link_tools)
            if show:
                if self._hover_link is not lk:
                    self._hover_link = lk
                    w.setCursor(Qt.PointingHandCursor)
                    QToolTip.showText(e.globalPosition().toPoint(),
                                      L.resolve(self.doc, lk).describe(), w)
            elif self._hover_link is not None:
                self._hover_link = None
                w.setCursor(Qt.OpenHandCursor if self._space_pan else self.tool_cursor())
                QToolTip.hideText()
        if kind == "press" and e.button() == Qt.MiddleButton:
            self.drag = {"type": "pan", "start": e.globalPosition(),
                         "sv": (self.horizontalScrollBar().value(), self.verticalScrollBar().value())}
            return
        self._gesture(w, kind, self.pt(e), e.modifiers(), e.buttons(), gpos=e.globalPosition())

    def _gesture(self, w, kind, p, mods, buttons, pressure=None, gpos=None, tool=None):
        pno = w.pno
        t = tool or self.tools.tool
        if self._space_pan or t == "hand":
            t = "hand"
        d = self.drag

        # ---- panning (hand tool, space, middle button)
        if d and d.get("type") == "pan":
            if kind == "move" and gpos is not None:
                delta = gpos - d["start"]
                self.horizontalScrollBar().setValue(int(d["sv"][0] - delta.x()))
                self.verticalScrollBar().setValue(int(d["sv"][1] - delta.y()))
            elif kind == "release":
                self.drag = None
            return
        if t == "hand":
            if kind == "press" and gpos is not None:
                self.drag = {"type": "pan", "start": gpos,
                             "sv": (self.horizontalScrollBar().value(), self.verticalScrollBar().value())}
            return

        if kind == "double":
            self._double(pno, p, t)
            return

        if t in ("select", "highlight", "underline", "strikeout"):
            self._text_tool(w, kind, p, t, mods)
        elif t in ("pen", "marker"):
            self._pen_tool(w, kind, p, t, pressure)
        elif t in ("line", "arrow", "rect", "ellipse", "textbox"):
            self._shape_tool(w, kind, p, t, mods)
        elif t == "eraser":
            self._eraser_tool(w, kind, p)
        elif t == "note" and kind == "release":
            text, ok = QInputDialog.getMultiLineText(self, "Add comment", "Comment:")
            if ok and text.strip():
                A.add_note(self.doc, pno, (p[0] - 10, p[1] - 10), text, self.tools.rgb("note"),
                           self.tools.author)
        elif t == "latex":
            self._latex_tool(w, kind, p)
        elif t == "edittext" and kind == "release":
            pt_ = self.doc.text(pno)
            c = pt_.char_at(*p)
            if c is None:
                self.status.emit("No text here")
                return
            self.editTextRequested.emit(pno, pt_.lines[c.line], p)

    # -- text selection & markup
    def _text_tool(self, w, kind, p, t, mods):
        pno = w.pno
        if kind == "press":
            if t == "select":
                xref = A.hit_annot(self.doc, pno, p, self.tol())
                if xref is not None:
                    self.clear_text_selection()
                    self.set_selected_annot((pno, xref))
                    self.drag = {"type": "move", "pno": pno, "start": p, "cur": p}
                    return
                self.set_selected_annot(None)
            if self.sel_pno != pno:
                self.clear_text_selection()
            self.sel_pno = pno
            self.sel_chars = []
            self.drag = {"type": "textsel", "pno": pno, "start": p, "moved": False}
            w.update()
        elif kind == "move" and self.drag:
            d = self.drag
            if d["type"] == "move":
                d["cur"] = p
                self.pages[d["pno"]].update()
            elif d["type"] == "textsel" and d["pno"] == pno:
                if math.dist(d["start"], p) > 2 / self.zoom:
                    d["moved"] = True
                    self.sel_chars = self.doc.text(pno).selection(d["start"], p)
                    w.update()
        elif kind == "release" and self.drag:
            d = self.drag
            self.drag = None
            if d["type"] == "move":
                dx, dy = d["cur"][0] - d["start"][0], d["cur"][1] - d["start"][1]
                if math.hypot(dx, dy) > 1 / self.zoom:
                    A.move_annots(self.doc, d["pno"], [self.sel_annot[1]], dx, dy)
                self.pages[d["pno"]].update()
                return
            if not d["moved"]:
                if t != "select":  # click on a word marks the word
                    self.sel_chars = self.doc.text(pno).word_at(*p)
                else:
                    self.sel_chars = []
            if t != "select" and self.sel_chars:
                self.mark_selection(t)
            elif self.sel_chars:
                self.status.emit(f"{len(self.selected_text())} characters selected "
                                 "— Ctrl+C to copy, right-click for more")
            w.update()

    # -- freehand
    def _pen_tool(self, w, kind, p, t, pressure):
        if kind == "press":
            self.drag = {"type": "stroke", "pno": w.pno, "pts": [p],
                         "pr": [pressure if pressure is not None else 1.0],
                         "tablet": pressure is not None}
        elif kind == "move" and self.drag and self.drag.get("type") == "stroke":
            d = self.drag
            if d["pno"] != w.pno:
                return
            last = d["pts"][-1]
            if math.dist(last, p) < 0.6 / self.zoom:
                return
            # light smoothing while drawing
            sp = (last[0] * 0.35 + p[0] * 0.65, last[1] * 0.35 + p[1] * 0.65)
            d["pts"].append(sp)
            d["pr"].append(pressure if pressure is not None else 1.0)
            w.update()
        elif kind == "release" and self.drag and self.drag.get("type") == "stroke":
            d = self.drag
            self.drag = None
            pts = d["pts"]
            if pressure is not None or not d["tablet"]:
                pts.append(p)
                d["pr"].append(d["pr"][-1])
            pts, pr = _simplify(pts, d["pr"], 0.15)
            width = self.tools.width(t)
            if t == "marker":
                A.add_ink(self.doc, d["pno"], [pts], self.tools.rgb(t), width, self.tools.author,
                          opacity=0.4, blend="Multiply")
            elif d["tablet"] and max(pr) - min(pr) > 0.05:
                widths = [width * (0.3 + 1.1 * v) for v in pr]
                A.add_pressure_stroke(self.doc, d["pno"], pts, widths, self.tools.rgb(t),
                                      self.tools.author)
            else:
                A.add_ink(self.doc, d["pno"], [pts], self.tools.rgb(t), width, self.tools.author)

    # -- shapes & text box
    def _shape_tool(self, w, kind, p, t, mods):
        if kind == "press":
            self.drag = {"type": "shape", "pno": w.pno, "start": p, "cur": p}
        elif kind == "move" and self.drag and self.drag.get("type") == "shape":
            self.drag["cur"] = _constrain(self.drag["start"], p, t, mods & Qt.ShiftModifier)
            w.update()
        elif kind == "release" and self.drag and self.drag.get("type") == "shape":
            d = self.drag
            self.drag = None
            p0 = d["start"]
            p1 = _constrain(p0, p, t, mods & Qt.ShiftModifier)
            tiny = math.dist(p0, p1) < 3 / self.zoom
            if t == "textbox":
                fs = self.tools.width("textbox")
                if tiny:
                    p1 = (p0[0] + 220, p0[1] + fs * 2.2)
                text, ok = QInputDialog.getMultiLineText(self, "Text box", "Text:")
                if ok and text.strip():
                    lines = text.count("\n") + 1
                    y1 = max(p1[1], p0[1] + fs * 1.45 * lines + 4)
                    A.add_textbox(self.doc, d["pno"], (p0[0], p0[1], p1[0], y1), text,
                                  self.tools.rgb("textbox"), fs, self.tools.author)
            elif not tiny:
                A.add_shape(self.doc, d["pno"], t, p0, p1, self.tools.rgb(t), self.tools.width(t),
                            self.tools.author)
            w.update()

    # -- eraser
    def _eraser_tool(self, w, kind, p):
        if kind == "press":
            self.drag = {"type": "erase", "pno": w.pno, "hits": set(), "cur": p}
        if self.drag and self.drag.get("type") == "erase" and kind in ("press", "move"):
            d = self.drag
            d["cur"] = p
            if d["pno"] == w.pno:
                x = A.hit_annot(self.doc, w.pno, p, 5 / self.zoom, shapes_only=True)
                if x is not None:
                    d["hits"].add(x)
            w.update()
        elif kind == "release" and self.drag and self.drag.get("type") == "erase":
            d = self.drag
            self.drag = None
            if d["hits"]:
                A.delete_annots(self.doc, d["pno"], d["hits"])
            w.update()

    # -- equation to LaTeX
    def _latex_tool(self, w, kind, p):
        if kind == "press":
            self.drag = {"type": "box", "pno": w.pno, "start": p, "cur": p}
        elif kind == "move":
            if self.drag and self.drag.get("type") == "box":
                self.drag["cur"] = p
                w.update()
            else:
                now = time.monotonic()
                if now - self._last_eq_check > 0.06:
                    self._last_eq_check = now
                    r = self.doc.text(w.pno).equation_rect(*p)
                    old = self.eq_hover
                    self.eq_hover = (w.pno, r) if r else None
                    if old != self.eq_hover:
                        w.update()
                        if old and old[0] != w.pno:
                            self.pages[old[0]].update()
        elif kind == "release" and self.drag and self.drag.get("type") == "box":
            d = self.drag
            self.drag = None
            r = pymupdf.Rect(d["start"], p).normalize()
            if r.width < 4 / self.zoom or r.height < 4 / self.zoom:
                r = self.doc.text(w.pno).equation_rect(*p)
                if r is None:
                    self.status.emit("No equation found here — drag a box around it instead")
                    w.update()
                    return
            self.latexRequested.emit(w.pno, r)
            w.update()

    def _double(self, pno, p, t):
        if t == "select":
            xref = A.hit_annot(self.doc, pno, p, self.tol())
            if xref is not None:
                self.edit_annot_comment(pno, xref)
                return
            self.sel_pno = pno
            self.sel_chars = self.doc.text(pno).word_at(*p)
            self.pages[pno].update()

    def edit_annot_comment(self, pno, xref):
        a = A.annot_by_xref(self.doc.page(pno), xref)
        if a is None:
            return
        label = "Text:" if a.type[1] == "FreeText" else "Comment:"
        text, ok = QInputDialog.getMultiLineText(self, "Edit " + a.type[1], label,
                                                 a.info.get("content", ""))
        if ok:
            A.set_annot_content(self.doc, pno, xref, text)

    def on_context(self, w: PageWidget, e):
        pno = w.pno
        p = (e.pos().x() / self.zoom, e.pos().y() / self.zoom)
        m = QMenu(self)
        xref = A.hit_annot(self.doc, pno, p, self.tol())
        if xref is not None:
            self.set_selected_annot((pno, xref))
            m.addAction("Edit comment…", lambda: self.edit_annot_comment(pno, xref))
            m.addAction("Change color…", lambda: self._recolor(pno, xref))
            m.addAction("Delete", self.delete_selected_annot)
            m.addSeparator()
        if self.sel_chars and self.sel_pno == pno:
            m.addAction("Copy", self.copy)
            m.addAction("Highlight", lambda: self.mark_selection("highlight"))
            m.addAction("Underline", lambda: self.mark_selection("underline"))
            m.addAction("Strike out", lambda: self.mark_selection("strikeout"))
            r = pymupdf.Rect()
            for c in self.sel_chars:
                if c.c.strip():
                    r |= c.rect
            m.addAction("Copy selection as LaTeX…",
                        lambda: self.latexRequested.emit(pno, r + (-2, -2, 2, 2)))
            m.addSeparator()
        eq = self.doc.text(pno).equation_rect(*p)
        if eq is not None:
            m.addAction("Copy equation as LaTeX…", lambda: self.latexRequested.emit(pno, eq))
        m.addAction("Add comment here…", lambda: self._note_at(pno, p))
        if m.actions():
            m.exec(e.globalPos())

    def _note_at(self, pno, p):
        text, ok = QInputDialog.getMultiLineText(self, "Add comment", "Comment:")
        if ok and text.strip():
            A.add_note(self.doc, pno, (p[0] - 10, p[1] - 10), text, self.tools.rgb("note"),
                       self.tools.author)

    def _recolor(self, pno, xref):
        from PySide6.QtWidgets import QColorDialog
        c = QColorDialog.getColor(parent=self)
        if c.isValid():
            A.set_annot_color(self.doc, pno, xref, (c.redF(), c.greenF(), c.blueF()))

    # ------------------------------------------------------------ search
    def set_search(self, hits):
        self.search_hits = hits
        self.search_idx = -1
        for w in self.pages:
            w.update()

    def next_hit(self, step=1):
        if not self.search_hits:
            return
        self.search_idx = (self.search_idx + step) % len(self.search_hits)
        pno, rects = self.search_hits[self.search_idx]
        self.scroll_to_rect(pno, rects[0])
        for w in self.pages:
            w.update()
        self.status.emit(f"Match {self.search_idx + 1} of {len(self.search_hits)}")

    # ------------------------------------------------------------ overlay
    def paint_overlay(self, w: PageWidget, p: QPainter):
        z = self.zoom
        pno = w.pno

        def qr(r):
            return QRectF(r[0] * z, r[1] * z, (r[2] - r[0]) * z, (r[3] - r[1]) * z)

        # search hits
        for i, (hp, rects) in enumerate(self.search_hits):
            if hp != pno:
                continue
            cur = i == self.search_idx
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 140, 0, 110) if cur else QColor(255, 220, 0, 80))
            for r in rects:
                p.drawRect(qr(r))

        # text selection: one even band per visual row
        if self.sel_chars and self.sel_pno == pno:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(40, 110, 230, 70))
            pt = self.doc.text(pno)
            from PySide6.QtGui import QPolygonF
            for r in pt.straight_rows(self.sel_chars):
                q = r.band(-0.82 * r.size, 0.25 * r.size)
                p.drawPolygon(QPolygonF([QPointF(v.x * z, v.y * z) for v in (q.ul, q.ur, q.lr, q.ll)]))
            for q in pt.vertical_quads(self.sel_chars):
                p.drawRect(qr(q.rect))

        # selected annotation
        if self.sel_annot and self.sel_annot[0] == pno:
            r = A.annot_display_rect(self.doc, pno, self.sel_annot[1])
            if r is not None:
                d = self.drag
                if d and d.get("type") == "move" and d["pno"] == pno:
                    r = r + (d["cur"][0] - d["start"][0], d["cur"][1] - d["start"][1]) * 2
                pen = QPen(QColor(40, 110, 230), 1.2, Qt.DashLine)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                p.drawRect(qr(r).adjusted(-3, -3, 3, 3))

        # equation hover (LaTeX tool)
        if self.eq_hover and self.eq_hover[0] == pno and not self.drag:
            p.setPen(QPen(QColor(120, 60, 220), 1.5, Qt.DashLine))
            p.setBrush(QColor(120, 60, 220, 25))
            p.drawRect(qr(self.eq_hover[1]))

        if self.flash and self.flash[0] == pno:
            y = self.flash[1] or 0.0
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 190, 0, 90))
            p.drawRect(QRectF(0, y * z - 3, w.width(), 16 * z))
            p.setBrush(QColor(230, 120, 0, 220))
            tri = [QPointF(2, y * z - 2), QPointF(14, y * z + 5), QPointF(2, y * z + 12)]
            from PySide6.QtGui import QPolygonF
            p.drawPolygon(QPolygonF(tri))

        d = self.drag
        if not d or d.get("pno") != pno:
            return
        tp = d["type"]
        if tp == "stroke":
            t = self.tools.tool
            c = self.tools.color(t)
            width = self.tools.width(t)
            if t == "marker":
                c.setAlpha(110)
            pts = d["pts"]
            if d["tablet"] and t == "pen":
                for i in range(1, len(pts)):
                    pw = width * (0.3 + 1.1 * d["pr"][i]) * z
                    p.setPen(QPen(c, pw, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                    p.drawLine(QPointF(pts[i - 1][0] * z, pts[i - 1][1] * z),
                               QPointF(pts[i][0] * z, pts[i][1] * z))
            else:
                path = QPainterPath(QPointF(pts[0][0] * z, pts[0][1] * z))
                for x, y in pts[1:]:
                    path.lineTo(x * z, y * z)
                p.setPen(QPen(c, width * z, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
        elif tp == "shape":
            t = self.tools.tool
            c = self.tools.color(t) if t != "textbox" else QColor(40, 110, 230)
            wd = self.tools.width(t) if t != "textbox" else 1
            p.setPen(QPen(c, max(1.0, wd * z), Qt.DashLine if t == "textbox" else Qt.SolidLine))
            p.setBrush(Qt.NoBrush)
            (x0, y0), (x1, y1) = d["start"], d["cur"]
            if t in ("line", "arrow"):
                p.drawLine(QPointF(x0 * z, y0 * z), QPointF(x1 * z, y1 * z))
                if t == "arrow":
                    ang = math.atan2(y1 - y0, x1 - x0)
                    L = max(6, wd * 4) * z
                    for s in (-1, 1):
                        a = ang + math.pi - s * 0.45
                        p.drawLine(QPointF(x1 * z, y1 * z),
                                   QPointF(x1 * z + L * math.cos(a), y1 * z + L * math.sin(a)))
            else:
                r = qr(pymupdf.Rect(d["start"], d["cur"]).normalize())
                if t == "ellipse":
                    p.drawEllipse(r)
                else:
                    p.drawRect(r)
        elif tp == "box":
            p.setPen(QPen(QColor(120, 60, 220), 1.5, Qt.DashLine))
            p.setBrush(QColor(120, 60, 220, 25))
            p.drawRect(qr(pymupdf.Rect(d["start"], d["cur"]).normalize()))
        elif tp == "erase":
            for x in d["hits"]:
                r = A.annot_display_rect(self.doc, pno, x)
                if r is not None:
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(255, 255, 255, 200))
                    p.drawRect(qr(r))
            cx, cy = d["cur"]
            p.setPen(QPen(QColor(200, 30, 30), 1))
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(cx * z, cy * z), 5, 5)


def _constrain(p0, p1, tool, shift):
    if not shift:
        return p1
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    if tool in ("line", "arrow"):
        ang = round(math.atan2(dy, dx) / (math.pi / 4)) * (math.pi / 4)
        L = math.hypot(dx, dy)
        return (p0[0] + L * math.cos(ang), p0[1] + L * math.sin(ang))
    s = max(abs(dx), abs(dy))
    return (p0[0] + math.copysign(s, dx or 1), p0[1] + math.copysign(s, dy or 1))


def _simplify(pts, pr, eps):
    """Drop points that add nothing (Ramer–Douglas–Peucker), keeping pressure."""
    if len(pts) < 3:
        return pts, pr
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        (x0, y0), (x1, y1) = pts[i], pts[j]
        dx, dy = x1 - x0, y1 - y0
        L = math.hypot(dx, dy) or 1e-9
        best, bk = -1, -1
        for k in range(i + 1, j):
            d = abs(dy * pts[k][0] - dx * pts[k][1] + x1 * y0 - y1 * x0) / L
            if d > best:
                best, bk = d, k
        if best > eps:
            keep[bk] = True
            stack += [(i, bk), (bk, j)]
    return [q for q, k in zip(pts, keep) if k], [v for v, k in zip(pr, keep) if k]
