"""OCR worker process: reads equation images, prints LaTeX (JSON lines).

No Qt here on purpose: it keeps the worker small.
"""
import json
import os
import sys

# ----------------------------------------------------------------- worker

def model_dir():
    if getattr(sys, "frozen", False):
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


