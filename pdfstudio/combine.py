"""File > Combine PDFs…: merge several PDFs into one new document.

The order is set in a list (drag, or Up/Down). Each source file becomes a
top-level bookmark, with that file's own bookmarks nested under it, and
links inside each file keep working. The result opens as a new, unsaved
document.
"""
from __future__ import annotations

import os

import pymupdf
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox,
                               QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMessageBox, QPushButton, QVBoxLayout)


class Source:
    """One input: a file on disk, or the open document (with its edits)."""

    def __init__(self, name: str, path: str | None = None, data: bytes | None = None):
        self.name = name
        self.path = path
        self.data = data

    def open(self) -> pymupdf.Document:
        if self.data is not None:
            return pymupdf.open(stream=self.data, filetype="pdf")
        return pymupdf.open(self.path)


def combine(sources: list[Source], bookmarks: bool = True) -> bytes:
    """Merge the sources in order and return the new PDF as bytes."""
    out = pymupdf.open()
    toc = []
    for src in sources:
        d = src.open()
        try:
            if d.needs_pass:
                raise ValueError(f"“{src.name}” is password-protected.")
            start = out.page_count
            # PyMuPDF's merge drops "named" links (the kind LaTeX papers use for
            # citations and references), so links are rebuilt below
            out.insert_pdf(d, links=False, annots=True)
            _copy_links(d, out, start)
            if bookmarks:
                toc.append([1, os.path.splitext(src.name)[0], start + 1])
                for entry in d.get_toc(simple=True):
                    lvl, title, page = entry[0], entry[1], entry[2]
                    if page >= 1:
                        toc.append([lvl + 1, title, start + page])
        finally:
            d.close()
    if toc:
        out.set_toc(toc)
    data = out.tobytes(garbage=1, deflate=True)
    out.close()
    return data


def _copy_links(src: pymupdf.Document, out: pymupdf.Document, start: int):
    """Re-create src's links in out, whose page `start` is src's first page."""
    for pno in range(src.page_count):
        page = out[start + pno]
        for l in src[pno].get_links():
            kind = l.get("kind")
            new = None
            if kind == pymupdf.LINK_URI and l.get("uri"):
                new = {"kind": pymupdf.LINK_URI, "from": l["from"], "uri": l["uri"]}
            elif kind in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED):
                target = l.get("page", -1)
                if target is None or target < 0 or target >= src.page_count:
                    continue
                to = l.get("to") or pymupdf.Point(0, 0)
                # the stored target point is kept as is: it is in the same
                # (PDF) coordinates the new page link uses
                new = {"kind": pymupdf.LINK_GOTO, "from": l["from"], "page": start + target,
                       "to": pymupdf.Point(to)}
            elif kind in (pymupdf.LINK_GOTOR, pymupdf.LINK_LAUNCH):
                new = {k: v for k, v in l.items() if k not in ("xref", "id")}
            if new is not None:
                try:
                    page.insert_link(new)
                except Exception:  # noqa: BLE001 - one odd link shouldn't stop the merge
                    pass


class CombineDialog(QDialog):
    def __init__(self, parent=None, current: Source | None = None, files=(), start_dir=""):
        super().__init__(parent)
        self.setWindowTitle("Combine PDFs")
        self.resize(620, 460)
        self.start_dir = start_dir
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("PDFs are combined in this order. Drag to reorder, or use Up / Down."))
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.InternalMove)
        self.list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.list.setIconSize(QSize(18, 18))
        self.list.model().rowsMoved.connect(self._update)
        lay.addWidget(self.list, 1)

        row = QHBoxLayout()
        for text, slot in (("Add files…", self.add_files), ("Remove", self.remove),
                           ("Up", lambda: self.move_rows(-1)), ("Down", lambda: self.move_rows(1))):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
            setattr(self, "btn_" + text.split()[0].lower().strip("…"), b)
        row.addStretch(1)
        lay.addLayout(row)

        self.bookmarks = QCheckBox("Add a bookmark for each file (keeps each file's own bookmarks too)")
        self.bookmarks.setChecked(True)
        lay.addWidget(self.bookmarks)
        self.summary = QLabel()
        lay.addWidget(self.summary)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = bb.button(QDialogButtonBox.Ok)
        self.ok.setText("Combine")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        if current is not None:
            self._add(current, note="open document")
        for f in files:
            self._add_path(f)
        self._update()

    # -------------------------------------------------------------- list
    def _add(self, src: Source, note=""):
        try:
            d = src.open()
            n = d.page_count
            locked = d.needs_pass
            d.close()
        except Exception as e:  # noqa: BLE001
            QMessageBox.warning(self, "Combine PDFs", f"Can't read {src.name}:\n{e}")
            return
        if locked:
            QMessageBox.warning(self, "Combine PDFs", f"{src.name} is password-protected and was skipped.")
            return
        extra = f"  ({note})" if note else ""
        it = QListWidgetItem(f"{src.name}   ·   {n} page{'s' if n != 1 else ''}{extra}")
        it.setData(Qt.UserRole, (src, n))
        it.setToolTip(src.path or src.name)
        self.list.addItem(it)

    def _add_path(self, path):
        self._add(Source(os.path.basename(path), path=path))

    def add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add PDFs", self.start_dir, "PDF files (*.pdf)")
        for p in paths:
            self._add_path(p)
            self.start_dir = os.path.dirname(p)
        self._update()

    def remove(self):
        for it in self.list.selectedItems():
            self.list.takeItem(self.list.row(it))
        self._update()

    def move_rows(self, step):
        rows = sorted((self.list.row(i) for i in self.list.selectedItems()), reverse=step > 0)
        if not rows:
            return
        for r in rows:
            to = r + step
            if 0 <= to < self.list.count():
                it = self.list.takeItem(r)
                self.list.insertItem(to, it)
                it.setSelected(True)
        self._update()

    def _update(self, *args):
        n = self.list.count()
        pages = sum(self.list.item(i).data(Qt.UserRole)[1] for i in range(n))
        self.summary.setText(f"{n} file{'s' if n != 1 else ''}, {pages} pages in total")
        self.ok.setEnabled(n >= 2)

    def sources(self) -> list[Source]:
        return [self.list.item(i).data(Qt.UserRole)[0] for i in range(self.list.count())]
