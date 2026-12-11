"""PDF For Physicists launcher.

    python run_pdfstudio.py [file.pdf]
    python run_pdfstudio.py --ocr-worker   (internal: equation reader process)
"""
import sys


def main():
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
