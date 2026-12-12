# PyInstaller spec: one-folder build (Windows, Linux) or a .app bundle (macOS).
#   pyinstaller PDFForPhysicists.spec --noconfirm
import sys
from PyInstaller.utils.hooks import collect_all, collect_data_files

datas = [("models/weights.pth", "models"), ("models/image_resizer.pth", "models")]
datas += [("pdfstudio/assets/logo.png", "pdfstudio/assets"),
          ("pdfstudio/assets/icon_small.png", "pdfstudio/assets")]
binaries, hiddenimports = [], ["pdfstudio.combine", "pdfstudio.printing", "PySide6.QtPrintSupport", "pdfstudio.ocr_worker", "pdfstudio.ocr", "onnxruntime", "pyclipper", "shapely"]
for pkg in ("pix2tex", "x_transformers", "timm", "albumentations", "munch", "rapidocr"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h
datas += collect_data_files("matplotlib", subdir="mpl-data")
# torchvision loads its compiled ops with torch.ops.load_library, which
# PyInstaller cannot see
from PyInstaller.utils.hooks import collect_dynamic_libs
binaries += collect_dynamic_libs("torchvision", destdir="torchvision")
binaries += collect_dynamic_libs("onnxruntime")
d, b, h = collect_all("onnxruntime")
datas += d; binaries += b; hiddenimports += h
import glob, os, torchvision
_tv = os.path.dirname(torchvision.__file__)
binaries += [(f, "torchvision") for pat in ("*.pyd", "*.so", "*.so.*") for f in glob.glob(os.path.join(_tv, pat))]

a = Analysis(
    ["run_pdfstudio.py"],
    datas=datas, binaries=binaries, hiddenimports=hiddenimports,
    excludes=["tkinter", "IPython", "jupyter", "notebook", "PyQt5", "PyQt6",
              "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore",
              "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtMultimedia"],
)
pyz = PYZ(a.pure)
IS_MAC = sys.platform == "darwin"
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="PDF For Physicists",
          icon="pdfstudio.icns" if IS_MAC else "pdfstudio.ico", console=False,
          version="version_info.txt" if sys.platform == "win32" else None)
coll = COLLECT(exe, a.binaries, a.datas, name="PDF For Physicists")

if IS_MAC:
    import re
    ver = re.search(r'AppVersion "([\d.]+)"', open("packaging/installer.iss", encoding="utf-8").read()).group(1)
    app = BUNDLE(
        coll, name="PDF For Physicists.app", icon="pdfstudio.icns",
        bundle_identifier="io.github.yunyu97.pdfforphysicists",
        info_plist={
            "CFBundleDisplayName": "PDF For Physicists",
            "CFBundleShortVersionString": ver,
            "CFBundleVersion": ver,
            "NSHighResolutionCapable": True,
            # appear in Finder's "Open With" for PDFs
            "CFBundleDocumentTypes": [{
                "CFBundleTypeName": "PDF document",
                "CFBundleTypeRole": "Editor",
                "LSHandlerRank": "Alternate",
                "LSItemContentTypes": ["com.adobe.pdf"],
            }],
        },
    )
