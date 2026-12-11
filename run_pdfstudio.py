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
    app = QApplication(sys.argv)
    app.setApplicationName("PDF For Physicists")
    app.setOrganizationName("PdfStudio")
    app.setStyle("Fusion")

    from pdfstudio.mainwindow import MainWindow
    w = MainWindow()
    w.show()
    files = [a for a in sys.argv[1:] if not a.startswith("-")]
    if files:
        w.open(files[0])
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
