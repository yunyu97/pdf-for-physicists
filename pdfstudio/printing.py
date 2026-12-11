"""Printing: File > Print… and Print preview.

Each page is rendered with its annotations (highlights, straight underlines,
drawings, notes, text boxes) and scaled to fit the printable area of the
paper, rotated when a landscape page goes on portrait paper or vice versa.
"""
from __future__ import annotations

import pymupdf
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtPrintSupport import (QAbstractPrintDialog, QPrintDialog, QPrinter,
                                    QPrintPreviewDialog)
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

from .docmodel import PdfDoc

MAX_DPI = 300        # plenty for text; keeps memory and spool size sane
PREVIEW_DPI = 200   # the preview window also prints with this, so keep it sharp


def _page_image(page: pymupdf.Page, dpi: float) -> QImage:
    z = dpi / 72
    pm = page.get_pixmap(matrix=pymupdf.Matrix(z, z), alpha=False, annots=True)
    return QImage(pm.samples, pm.width, pm.height, pm.stride, QImage.Format_RGB888).copy()


def paint_pages(doc: PdfDoc, printer: QPrinter, pages, dpi=None, progress=None) -> int:
    """Paint `pages` (0-based) onto `printer`. Returns the number printed."""
    painter = QPainter()
    if not painter.begin(printer):
        raise RuntimeError("The printer could not be started.")
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    dev_dpi = printer.resolution()
    dpi = min(dpi or dev_dpi, MAX_DPI, dev_dpi)
    done = 0
    try:
        for k, pno in enumerate(pages):
            if progress is not None:
                if progress.wasCanceled():
                    break
                progress.setValue(k)
                progress.setLabelText(f"Printing page {pno + 1}  ({k + 1} of {len(pages)})…")
                QApplication.processEvents()
            if k:
                printer.newPage()
            page = doc.page(pno)
            pw, ph = page.rect.width, page.rect.height
            area = printer.pageRect(QPrinter.Unit.DevicePixel)
            aw, ah = area.width(), area.height()
            img = _page_image(page, dpi)
            painter.save()
            rotate = (pw > ph) != (aw > ah) and abs(pw - ph) > 1
            if rotate:            # turn the page to match the paper
                painter.translate(aw, 0)
                painter.rotate(90)
                aw, ah = ah, aw
            s = min(aw / pw, ah / ph)                 # device pixels per point
            w, h = pw * s, ph * s
            painter.drawImage(QRectF((aw - w) / 2, (ah - h) / 2, w, h), img)
            painter.restore()
            done += 1
    finally:
        painter.end()
    return done


def print_dialog(doc: PdfDoc, current_page: int, parent=None):
    printer = QPrinter(QPrinter.HighResolution)
    printer.setDocName(doc.path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1])
    printer.setFromTo(1, doc.page_count)
    dlg = QPrintDialog(printer, parent)
    dlg.setWindowTitle("Print")
    dlg.setOption(QAbstractPrintDialog.PrintToFile, True)
    dlg.setOption(QAbstractPrintDialog.PrintPageRange, True)
    dlg.setOption(QAbstractPrintDialog.PrintCurrentPage, True)
    dlg.setOption(QAbstractPrintDialog.PrintSelection, False)
    if dlg.exec() != QPrintDialog.Accepted:
        return 0
    rng = printer.printRange()
    if rng == QPrinter.PrintRange.CurrentPage:
        pages = [current_page]
    elif rng == QPrinter.PrintRange.PageRange:
        a, b = max(1, printer.fromPage()), min(doc.page_count, printer.toPage() or doc.page_count)
        pages = list(range(a - 1, b))
    else:
        pages = list(range(doc.page_count))
    # if the driver can't make copies itself, send the pages several times
    copies = 1 if printer.supportsMultipleCopies() else max(1, printer.copyCount())
    pages = pages * copies
    prog = QProgressDialog("Printing…", "Cancel", 0, len(pages), parent)
    prog.setWindowTitle("Print")
    prog.setMinimumDuration(400)
    prog.setAutoClose(False)
    prog.setAutoReset(False)
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        n = paint_pages(doc, printer, pages, progress=prog)
    except Exception as e:  # noqa: BLE001
        QApplication.restoreOverrideCursor()
        prog.close()
        QMessageBox.warning(parent, "Print", f"Printing failed: {e}")
        return 0
    QApplication.restoreOverrideCursor()
    prog.close()
    return n


def print_preview(doc: PdfDoc, parent=None):
    printer = QPrinter(QPrinter.HighResolution)
    dlg = QPrintPreviewDialog(printer, parent)
    dlg.setWindowTitle("Print preview")
    dlg.resize(1000, 800)

    def paint(p):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            paint_pages(doc, p, list(range(doc.page_count)), dpi=PREVIEW_DPI)
        finally:
            QApplication.restoreOverrideCursor()
    dlg.paintRequested.connect(paint)
    dlg.exec()
