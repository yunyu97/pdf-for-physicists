"""The open PDF: one PyMuPDF document with an undo journal.

Every change goes through `op()`, which wraps it in a journal operation so
Undo/Redo work for annotations, drawings, text edits and page operations.
"""
from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager

import pymupdf
from PySide6.QtCore import QObject, Signal

from .textlayout import DocFonts, PageText, analyze_doc_fonts


def _have_operation(pdf):
    """Fixed copy of PyMuPDF's JM_have_operation.

    The original asks MuPDF for the current undo step, which *throws* while
    an operation is open, so insert_font/insert_text/redactions failed under
    the undo journal. Inside an operation the answer is simply "yes".
    """
    if pdf.m_internal.journal:
        try:
            return 1 if pymupdf.mupdf.pdf_undoredo_step(pdf, 0) else 0
        except Exception as e:  # noqa: BLE001
            if "during an operation" in str(e):
                return 1
            raise
    return 1


pymupdf.JM_have_operation = _have_operation


class PdfDoc(QObject):
    # list of changed page numbers, or None when the page structure changed
    changed = Signal(object)

    def __init__(self, path: str, data: bytes | None = None, untitled: bool = False):
        """Open `path`, or, with `data`, a document made in memory (e.g. a
        combined PDF). An untitled document has never been saved: `path` is
        only the suggested file name and Save asks where to put it."""
        super().__init__()
        self.path = os.path.abspath(path)
        self.untitled = untitled
        if data is None:
            with open(self.path, "rb") as f:
                data = f.read()
        # Opened from memory so the file is never locked and Save can
        # overwrite it in place.
        self.doc = pymupdf.open(stream=data, filetype="pdf")
        if self.doc.needs_pass:
            raise ValueError("Password-protected PDFs are not supported yet.")
        self.doc.journal_enable()
        self.fonts: DocFonts = analyze_doc_fonts(self.doc)
        self._text: dict[int, PageText] = {}
        self.version = 0
        self.dirty = untitled
        self._in_op = False

    # ------------------------------------------------------------------
    @property
    def page_count(self):
        return self.doc.page_count

    def page(self, pno: int) -> pymupdf.Page:
        return self.doc[pno]

    def text(self, pno: int) -> PageText:
        t = self._text.get(pno)
        if t is None:
            t = PageText(self.doc[pno], self.fonts)
            self._text[pno] = t
        return t

    @contextmanager
    def op(self, name: str, pages=None, structural=False):
        """Run a change as one undoable step.

        pages: page numbers whose rendering/text changes (None = all).
        """
        if self._in_op:  # nested: fold into the outer op
            yield
            return
        self._in_op = True
        self.doc.journal_start_op(name)
        try:
            yield
        finally:
            self.doc.journal_stop_op()
            self._in_op = False
        self._after_change(None if structural else pages, structural)

    def _after_change(self, pages, structural=False):
        self.version += 1
        self.dirty = True
        if pages is None or structural:
            self._text.clear()
        else:
            for p in pages:
                self._text.pop(p, None)
        self.changed.emit(None if (structural or pages is None) else list(pages))

    def apply_unjournaled(self, fn):
        """Run fn(document) for changes MuPDF can't journal (inserting pages).

        The document is rebuilt, so the undo history starts over.
        """
        tmp = pymupdf.open(stream=self.doc.tobytes(), filetype="pdf")
        try:
            fn(tmp)
            data = tmp.tobytes()
        finally:
            tmp.close()
        old = self.doc
        self.doc = pymupdf.open(stream=data, filetype="pdf")
        self.doc.journal_enable()
        old.close()
        self._after_change(None, True)

    def can_undo(self):
        return bool(self.doc.journal_can_do()["undo"])

    def can_redo(self):
        return bool(self.doc.journal_can_do()["redo"])

    def undo(self):
        if self.can_undo():
            self.doc.journal_undo()
            self._after_change(None, True)

    def redo(self):
        if self.can_redo():
            self.doc.journal_redo()
            self._after_change(None, True)

    # ------------------------------------------------------------------
    def save(self, path: str | None = None):
        path = os.path.abspath(path or self.path)
        d = os.path.dirname(path)
        fd, tmp = tempfile.mkstemp(suffix=".pdf", dir=d)
        os.close(fd)
        try:
            self.doc.save(tmp, garbage=1, deflate=True)
            os.replace(tmp, path)
        except Exception:
            if os.path.exists(tmp):
                os.remove(tmp)
            raise
        self.path = path
        self.dirty = False
        self.untitled = False

    # ------------------------------------------------------------------
    # coordinate helpers: display (rotated) <-> page (unrotated) space
    @staticmethod
    def to_page(page: pymupdf.Page, obj):
        if page.rotation == 0:
            return obj
        return obj * page.derotation_matrix

    @staticmethod
    def to_display(page: pymupdf.Page, obj):
        if page.rotation == 0:
            return obj
        return obj * page.rotation_matrix
