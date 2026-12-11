"""Side panels: page thumbnails, table of contents, comments."""
from __future__ import annotations

import pymupdf
from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPixmap, QBrush
from PySide6.QtWidgets import (QAbstractItemView, QListWidget, QListWidgetItem, QMenu,
                               QTreeWidget, QTreeWidgetItem)

from . import annots as A
from .docmodel import PdfDoc

THUMB_W = 120

TYPE_LABEL = {
    "Highlight": "Highlight", "Underline": "Underline", "StrikeOut": "Strike-out",
    "Text": "Note", "FreeText": "Text box", "Ink": "Drawing", "Polygon": "Drawing",
    "Line": "Line", "Square": "Rectangle", "Circle": "Ellipse", "PolyLine": "Drawing",
    "Squiggly": "Squiggly", "Stamp": "Stamp", "Caret": "Caret",
}


class ThumbPanel(QListWidget):
    pageActivated = Signal(int)
    pageMenu = Signal(int, object)   # pno, global pos

    def __init__(self, parent=None):
        super().__init__(parent)
        self.doc: PdfDoc | None = None
        self.setViewMode(QListWidget.IconMode)
        self.setFlow(QListWidget.TopToBottom)
        self.setWrapping(False)
        self.setIconSize(QSize(THUMB_W, int(THUMB_W * 1.4)))
        self.setSpacing(6)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setUniformItemSizes(False)
        self.itemClicked.connect(lambda it: self.pageActivated.emit(self.row(it)))
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self._todo: set[int] = set()
        self._timer = QTimer(self, interval=0, timeout=self._render_some)
        self.verticalScrollBar().valueChanged.connect(lambda _: self._timer.start())

    def set_doc(self, doc: PdfDoc | None):
        self.doc = doc
        self.rebuild()

    def rebuild(self):
        self.clear()
        if not self.doc:
            return
        blank = QPixmap(THUMB_W, int(THUMB_W * 1.3))
        blank.fill(Qt.white)
        for i in range(self.doc.page_count):
            it = QListWidgetItem(QIcon(blank), str(i + 1))
            it.setTextAlignment(Qt.AlignHCenter)
            self.addItem(it)
        self._todo = set(range(self.doc.page_count))
        self._timer.start()

    def invalidate(self, pages):
        if pages is None:
            self.rebuild()
            return
        self._todo |= set(pages)
        self._timer.start()

    def _render_some(self):
        if not self.doc or not self._todo:
            self._timer.stop()
            return
        # visible ones first
        vis = [p for p in self._todo if not self.visualItemRect(self.item(p)).isEmpty()
               and self.viewport().rect().intersects(self.visualItemRect(self.item(p)))] \
            if self.count() else []
        p = min(vis) if vis else min(self._todo)
        self._todo.discard(p)
        if p >= self.count():
            return
        page = self.doc.page(p)
        z = THUMB_W / page.rect.width
        pm = page.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False)
        img = QImage(pm.samples, pm.width, pm.height, pm.stride, QImage.Format_RGB888).copy()
        self.item(p).setIcon(QIcon(QPixmap.fromImage(img)))
        if not vis and len(self._todo) > 0:
            self._timer.setInterval(15)  # background: go slower
        else:
            self._timer.setInterval(0)

    def set_current(self, pno):
        if 0 <= pno < self.count():
            self.blockSignals(True)
            self.setCurrentRow(pno)
            self.blockSignals(False)
            self.scrollToItem(self.item(pno))

    def selected_pages(self):
        return sorted(self.row(i) for i in self.selectedItems())

    def _menu(self, pos):
        it = self.itemAt(pos)
        if it is None:
            return
        if not it.isSelected():
            self.setCurrentItem(it)
        self.pageMenu.emit(self.row(it), self.mapToGlobal(pos))


class TocPanel(QTreeWidget):
    pageActivated = Signal(int, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.itemClicked.connect(self._clicked)

    def set_doc(self, doc: PdfDoc | None):
        self.clear()
        if not doc:
            return
        try:
            toc = doc.doc.get_toc(simple=False)
        except Exception:
            toc = []
        stack = [(0, self.invisibleRootItem())]
        for entry in toc:
            lvl, title, page = entry[0], entry[1], entry[2]
            dest = entry[3] if len(entry) > 3 else {}
            y = 0.0
            if isinstance(dest, dict) and dest.get("to") is not None and page >= 1:
                try:
                    pg = doc.page(page - 1)
                    y = max(0.0, pg.rect.height - dest["to"].y) if dest["to"].y > 0 else 0.0
                except Exception:
                    y = 0.0
            while stack and stack[-1][0] >= lvl:
                stack.pop()
            parent = stack[-1][1] if stack else self.invisibleRootItem()
            it = QTreeWidgetItem(parent, [title])
            it.setData(0, Qt.UserRole, (page - 1, y))
            stack.append((lvl, it))
        self.expandToDepth(0)

    def _clicked(self, it, _col):
        p, y = it.data(0, Qt.UserRole)
        if p is not None and p >= 0:
            self.pageActivated.emit(p, y)

    def is_empty(self):
        return self.topLevelItemCount() == 0


class CommentsPanel(QTreeWidget):
    annotActivated = Signal(int, int)     # pno, xref
    annotEdit = Signal(int, int)
    annotDelete = Signal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setWordWrap(True)
        self.doc: PdfDoc | None = None
        self.itemClicked.connect(self._clicked)
        self.itemDoubleClicked.connect(self._dbl)
        self.setContextMenuPolicy(Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self._timer = QTimer(self, singleShot=True, interval=250, timeout=self.refresh)

    def set_doc(self, doc):
        self.doc = doc
        self.refresh()

    def refresh_later(self):
        self._timer.start()

    def refresh(self):
        self.clear()
        if not self.doc:
            return
        groups = {}
        for pno, xref, t, author, content, subject, rect in A.all_annotations(self.doc):
            g = groups.get(pno)
            if g is None:
                g = QTreeWidgetItem(self, [f"Page {pno + 1}"])
                f = g.font(0)
                f.setBold(True)
                g.setFont(0, f)
                groups[pno] = g
            label = TYPE_LABEL.get(t, t)
            head = f"{label}" + (f" · {author}" if author else "")
            body = content.strip() or (f"“{subject.strip()[:80]}”" if subject and t in
                                       ("Highlight", "Underline", "StrikeOut") else "")
            text = head + ("\n" + body if body else "")
            it = QTreeWidgetItem(g, [text])
            it.setData(0, Qt.UserRole, (pno, xref))
            it.setToolTip(0, content or subject or label)
        self.expandAll()

    def _clicked(self, it, _):
        d = it.data(0, Qt.UserRole)
        if d:
            self.annotActivated.emit(*d)

    def _dbl(self, it, _):
        d = it.data(0, Qt.UserRole)
        if d:
            self.annotEdit.emit(*d)

    def _menu(self, pos):
        it = self.itemAt(pos)
        d = it.data(0, Qt.UserRole) if it else None
        if not d:
            return
        m = QMenu(self)
        m.addAction("Edit comment…", lambda: self.annotEdit.emit(*d))
        m.addAction("Delete", lambda: self.annotDelete.emit(*d))
        m.exec(self.mapToGlobal(pos))
