"""OCR worker process: reads equation images, prints LaTeX (JSON lines).

No Qt here on purpose: it keeps the worker small.
"""
import json
import os
import sys

# ----------------------------------------------------------------- worker

def model_dir():
    if getattr(sys, "frozen", False):
        # PyInstaller's data folder: _internal on Windows/Linux, inside the .app on macOS
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass and os.path.isdir(os.path.join(meipass, "models")):
            return os.path.join(meipass, "models")
        base = os.path.dirname(sys.executable)
        for cand in (os.path.join(base, "models"), os.path.join(base, "_internal", "models")):
            if os.path.isdir(cand):
                return cand
        return os.path.join(base, "models")
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "models")


def ocr_worker_main():
    """Entry point of the OCR worker process (no Qt imported here)."""
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
    out = sys.stdout
    sys.stdout = sys.stderr  # keep library chatter off the protocol channel

    def send(obj):
        out.write(json.dumps(obj) + "\n")
        out.flush()

    try:
        from munch import Munch
        from PIL import Image
        import pix2tex
        from pix2tex.cli import LatexOCR
        base = os.path.dirname(pix2tex.__file__)
        md = model_dir()
        args = Munch({"config": os.path.join(base, "model", "settings", "config.yaml"),
                      "checkpoint": os.path.join(md, "weights.pth"),
                      "no_cuda": True, "no_resize": False})
        if not os.path.exists(args.checkpoint):
            raise FileNotFoundError(f"Model weights not found in {md}")
        model = LatexOCR(args)
    except BaseException as e:  # noqa: BLE001 - report anything, incl. MemoryError
        send({"ready": False, "error": f"{type(e).__name__}: {e}"})
        return
    send({"ready": True})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            img = Image.open(req["image"]).convert("RGB")
            latex = model(img)
            send({"id": req["id"], "latex": postprocess(latex)})
        except BaseException as e:  # noqa: BLE001
            send({"id": req.get("id") if isinstance(req, dict) else None,
                  "error": f"{type(e).__name__}: {e}"})


def postprocess(s: str) -> str:
    """Small clean-ups of pix2tex output."""
    import re
    s = s.strip()
    s = re.sub(r"\\operatorname\*?\{(log|exp|sin|cos|tan|max|min|arg|lim|det|sup|inf)\}",
               r"\\\1", s)
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\{\s+", "{", s)
    s = re.sub(r"\s+\}", "}", s)
    return s




# ------------------------------------------------------------- text OCR
def text_worker_main():
    """Text-recognition worker process (RapidOCR, no Qt).

    Requests:  {"id": n, "image": "page.png"}
    Replies:   {"id": n, "words": [[text, score, [[x, y] x4]], ...]}
    """
    out = sys.stdout
    sys.stdout = sys.stderr
    import logging

    def send(obj):
        out.write(json.dumps(obj) + "\n")
        out.flush()

    try:
        logging.getLogger("RapidOCR").setLevel(logging.WARNING)
        import numpy as np
        from PIL import Image
        from rapidocr import RapidOCR
        engine = RapidOCR()
    except BaseException as e:  # noqa: BLE001
        send({"ready": False, "error": f"{type(e).__name__}: {e}"})
        return
    send({"ready": True})
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = {}
        try:
            req = json.loads(line)
            img = np.array(Image.open(req["image"]).convert("RGB"))
            r = engine(img, return_word_box=True)
            words = []
            if r is not None and getattr(r, "word_results", None):
                for ln in r.word_results:
                    for text, score, box in ln:
                        words.append([text, float(score), [[float(x), float(y)] for x, y in box]])
            elif r is not None and r.txts:
                for text, score, box in zip(r.txts, r.scores, r.boxes):
                    words.append([text, float(score), [[float(x), float(y)] for x, y in box]])
            send({"id": req["id"], "words": words})
        except BaseException as e:  # noqa: BLE001
            send({"id": req.get("id"), "error": f"{type(e).__name__}: {e}"})
        finally:
            try:
                os.remove(req.get("image", ""))
            except OSError:
                pass
