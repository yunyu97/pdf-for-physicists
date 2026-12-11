"""Editing the PDF's own text and pages."""
from __future__ import annotations

import statistics
from collections import Counter

import pymupdf
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QLabel, QLineEdit, QVBoxLayout)

from .docmodel import PdfDoc

BASE14 = {
    # (serif, mono, bold, italic) -> base-14 font
    (True, False, False, False): "tiro", (True, False, True, False): "tibo",
    (True, False, False, True): "tiit", (True, False, True, True): "tibi",
    (False, False, False, False): "helv", (False, False, True, False): "hebo",
    (False, False, False, True): "heit", (False, False, True, True): "hebi",
    (False, True, False, False): "cour", (False, True, True, False): "cobo",
    (False, True, False, True): "coit", (False, True, True, True): "cobi",
}


class EditTextDialog(QDialog):
    def __init__(self, text, size, has_math, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Edit text")
        self.resize(640, 160)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.line = QLineEdit(text)
        self.line.selectAll()
        form.addRow("Text:", self.line)
        self.size = QDoubleSpinBox()
        self.size.setRange(3, 96)
        self.size.setDecimals(1)
        self.size.setValue(size)
        form.addRow("Font size:", self.size)
        self.keep_font = QCheckBox("Reuse the document's own font when it has every character")
        self.keep_font.setChecked(True)
        form.addRow("", self.keep_font)
        lay.addLayout(form)
        if has_math:
            w = QLabel("This line contains equation symbols. They will be replaced by plain text; "
                       "to change an equation, add a text box instead.")
            w.setWordWrap(True)
            w.setStyleSheet("color: #a05a00;")
            lay.addWidget(w)
        note = QLabel("The line is replaced in place; surrounding text does not reflow.")
        note.setStyleSheet("color: #666;")
        lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


def _find_font_xref(page: pymupdf.Page, fontname: str):
    for xref, ext, ftype, basefont, name, enc, *_ in page.get_fonts(full=True):
        if basefont == fontname or basefont.split("+")[-1] == fontname.split("+")[-1]:
            return xref
    return 0


def edit_line(doc: PdfDoc, pno: int, chars, parent=None) -> bool:
    page = doc.page(pno)
    if page.rotation:
        raise ValueError("Editing text on rotated pages isn't supported; rotate it back first.")
    ink = [c for c in chars if c.c.strip()]
    if not ink:
        return False
    text = "".join(c.c for c in chars).strip()
    plain = [c for c in ink if not c.math] or ink
    size = Counter(round(c.size, 1) for c in plain).most_common(1)[0][0]
    core = [c for c in plain if abs(c.size - size) < 0.2]
    base = statistics.median(c.oy for c in core)
    ref = core[0]
    dlg = EditTextDialog(text, size, any(c.math for c in ink), parent)
    if dlg.exec() != QDialog.Accepted:
        return False
    new = dlg.line.text()
    fs = dlg.size.value()
    x0 = min(c.x0 for c in ink)
    x1 = max(c.x1 for c in ink)
    color = pymupdf.sRGB_to_pdf(ref.color)

    # choose font: the embedded original if it covers the new text
    fontname, fontbuffer = None, None
    if dlg.keep_font.isChecked():
        try:
            xref = _find_font_xref(page, ref.font)
            if xref:
                _, ext, _, buf = page.parent.extract_font(xref)
                if buf and ext not in ("n/a", ""):
                    f = pymupdf.Font(fontbuffer=buf)
                    if all(f.has_glyph(ord(ch)) for ch in new if ch.strip()) and \
                            all(f.text_length(ch, 10) > 0 for ch in new if ch.strip()):
                        fontname, fontbuffer = "PSEdit%d" % xref, buf
        except Exception:
            fontname = None
    if fontname is None:
        flags = ref.flags
        key = (bool(flags & 4) or "times" in ref.font.lower() or "rom" in ref.font.lower(),
               bool(flags & 8), bool(flags & 16) or "bold" in ref.font.lower() or "medi" in ref.font.lower(),
               bool(flags & 2) or "ital" in ref.font.lower())
        if key[1]:
            key = (False,) + key[1:]
        fontname = BASE14.get(key, "tiro")

    with doc.op("edit text", [pno]):
        page = doc.page(pno)
        r = pymupdf.Rect(x0 - 0.3, base - 0.62 * size, x1 + 0.3, base + 0.05 * size)
        page.add_redact_annot(r)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                              text=pymupdf.PDF_REDACT_TEXT_REMOVE)
        if new.strip():
            if fontbuffer is not None:
                page.insert_font(fontname=fontname, fontbuffer=fontbuffer)
                f = pymupdf.Font(fontbuffer=fontbuffer)
                if f.has_glyph(32) and f.text_length(" ", fs) > 0.15 * fs:
                    page.insert_text((x0, base), new, fontsize=fs, fontname=fontname, color=color)
                else:
                    # TeX subset fonts have no usable space (missing or zero
                    # width): place word by word, using the line's own gaps
                    gaps = sorted(c.x1 - c.x0 for c in chars if c.c == " " and c.x1 > c.x0)
                    space = gaps[len(gaps) // 2] * fs / size if gaps else 0.25 * fs
                    x = x0
                    for word in new.split(" "):
                        if word:
                            page.insert_text((x, base), word, fontsize=fs, fontname=fontname,
                                             color=color)
                            x += f.text_length(word, fs)
                        x += space
            else:
                page.insert_text((x0, base), new, fontsize=fs, fontname=fontname, color=color)
    return True


# ------------------------------------------------------------------ pages
def rotate_pages(doc: PdfDoc, pnos, delta):
    with doc.op("rotate", structural=True):
        for p in pnos:
            pg = doc.page(p)
            pg.set_rotation((pg.rotation + delta) % 360)


def delete_pages(doc: PdfDoc, pnos):
    with doc.op("delete pages", structural=True):
        for p in sorted(pnos, reverse=True):
            doc.doc.delete_page(p)


def insert_blank(doc: PdfDoc, after):
    ref = doc.page(max(0, min(after, doc.page_count - 1))).rect if doc.page_count else pymupdf.paper_rect("letter")
    # MuPDF can't insert pages while journalling (undo) is on
    doc.apply_unjournaled(lambda d: d.new_page(after + 1, width=ref.width, height=ref.height))


def insert_pdf(doc: PdfDoc, path, after):
    src = pymupdf.open(path)
    try:
        doc.apply_unjournaled(lambda d: d.insert_pdf(src, start_at=after + 1))
    finally:
        src.close()


def move_page(doc: PdfDoc, pno, to):
    if to < 0 or to >= doc.page_count or to == pno:
        return
    with doc.op("move page", structural=True):
        # move_page(pno, to) inserts *before* `to`; -1 means end
        if to > pno:
            dest = to + 1 if to + 1 < doc.page_count else -1
        else:
            dest = to
        doc.doc.move_page(pno, dest)


def flatten(doc: PdfDoc):
    with doc.op("flatten", structural=True):
        doc.doc.bake(annots=True, widgets=False)
