"""PDF For Physicists launcher.

    python run_pdfstudio.py [file.pdf]
    python run_pdfstudio.py --ocr-worker   (internal: equation reader process)
"""
import sys


def main():
    if "--ocr-test" in sys.argv:
        # self-test of text recognition, used by the release build:
        #   PDF For Physicists.exe --ocr-test image.png   -> prints the text
        import json
        import numpy as np
        from PIL import Image
        from rapidocr import RapidOCR
        img = np.array(Image.open(sys.argv[sys.argv.index("--ocr-test") + 1]).convert("RGB"))
        r = RapidOCR()(img, return_word_box=True)
        sys.stdout.write(json.dumps({"text": " ".join(r.txts or [])}) + "\n")
        sys.stdout.flush()
        return
    if "--ocr-text-worker" in sys.argv:
        from pdfstudio.ocr_worker import text_worker_main  # no Qt in the worker
        text_worker_main()
        return
    if "--ocr-worker" in sys.argv:
        from pdfstudio.ocr_worker import ocr_worker_main  # no Qt in the worker
        ocr_worker_main()
        return

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    from PySide6.QtCore import QEvent, QObject

    class FileOpenCatcher(QObject):
        """macOS opens files (double-click, Open With, dropping on the Dock icon)
        with a FileOpen event instead of a command-line argument."""
        def __init__(self):
            super().__init__()
            self.window = None
            self.pending = []

        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.FileOpen:
                path = ev.file()
                if path.lower().endswith(".pdf"):
                    if self.window is not None:
                        self.window.open(path)
                    else:
                        self.pending.append(path)
                return True
            return False

    app = QApplication(sys.argv)
    catcher = FileOpenCatcher()
    app.installEventFilter(catcher)
    app.setApplicationName("PDF For Physicists")
    app.setOrganizationName("PdfStudio")
    app.setStyle("Fusion")

    if "--print-test" in sys.argv:
        # release-build self-test: print a PDF to a PDF file through Qt's printing
        #   --print-test in.pdf out.pdf
        import json
        from PySide6.QtPrintSupport import QPrinter
        from pdfstudio.docmodel import PdfDoc
        from pdfstudio.printing import paint_pages
        i = sys.argv.index("--print-test")
        doc = PdfDoc(sys.argv[i + 1])
        printer = QPrinter(QPrinter.HighResolution)
        printer.setOutputFormat(QPrinter.PdfFormat)
        printer.setOutputFileName(sys.argv[i + 2])
        n = paint_pages(doc, printer, list(range(doc.page_count)))
        sys.stdout.write(json.dumps({"printed": n, "pages": doc.page_count}) + "\n")
        sys.stdout.flush()
        sys.exit(0 if n == doc.page_count else 1)

    from pdfstudio.mainwindow import MainWindow
    w = MainWindow()
    w.show()
    if "--smoke-test" in sys.argv:
        # used by the release build: open a PDF in the real window, check the
        # basics, print a JSON report and exit (non-zero on failure)
        import json
        from PySide6.QtCore import QTimer
        pdf = sys.argv[sys.argv.index("--smoke-test") + 1]

        def report():
            rep = {"platform": app.platformName()}
            try:
                w.open(pdf)
                app.processEvents()
                d = w.doc
                pt = d.text(0)
                rows = pt.straight_rows(pt.chars)
                w.view.pages[0].grab()            # really renders the page
                rep.update(pages=d.page_count, title=w.windowTitle(), chars=len(pt.chars),
                           rows=len(rows), links=len(w.view.links_on(0)))
                ok = d.page_count > 0 and len(pt.chars) > 100 and len(rows) > 5
            except Exception as e:  # noqa: BLE001
                rep["error"] = f"{type(e).__name__}: {e}"
                ok = False
            rep["ok"] = ok
            sys.stdout.write(json.dumps(rep) + "\n")
            sys.stdout.flush()
            if w.doc:
                w.doc.dirty = False
            app.exit(0 if ok else 1)
        QTimer.singleShot(200, report)
        sys.exit(app.exec())
    files = [a for a in sys.argv[1:] if not a.startswith("-") and a.lower().endswith(".pdf")]
    catcher.window = w
    files += catcher.pending          # files macOS asked to open during start-up
    if files:
        w.open(files[-1])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
