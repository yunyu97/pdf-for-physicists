"""Make the extra PDFs the demo uses, from the demo paper.

    python scripts/make_demo_inputs.py demo/JHEP11-2025-022.pdf

Writes:
  test_pdfs/photocopy.pdf  three pages of the paper as a skewed, noisy scan
                           (no text layer), for the text-recognition scene
  demo/cover.pdf           a one-page cover sheet, for the combine scene
"""
import io
import os
import random
import sys

import numpy as np
import pymupdf
from PIL import Image, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
paper = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "demo", "JHEP11-2025-022.pdf")
src = pymupdf.open(paper)

# --- photocopy: rasterized, slightly rotated, grey paper, toner noise
random.seed(1)
np.random.seed(1)
out = pymupdf.open()
for pno in (0, 7, 8):
    pg = src[pno]
    pix = pg.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
    im = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    im = im.rotate(random.choice([-0.7, 0.5, 0.9]), resample=Image.BICUBIC, fillcolor=245)
    a = np.asarray(im).astype(np.float32)
    a = a * 0.92 + 12 + np.random.normal(0, 9, a.shape)
    a[np.random.rand(*a.shape) < 0.0015] = 40
    im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.6))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=70)
    p = out.new_page(width=pg.rect.width, height=pg.rect.height)
    p.insert_image(p.rect, stream=buf.getvalue())
os.makedirs(os.path.join(ROOT, "test_pdfs"), exist_ok=True)
out.save(os.path.join(ROOT, "test_pdfs", "photocopy.pdf"))

# --- cover sheet
w, h = src[0].rect.width, src[0].rect.height
cov = pymupdf.open()
p = cov.new_page(width=w, height=h)
p.draw_rect(pymupdf.Rect(0, 0, w, 150), color=None, fill=(0.86, 0.86, 1.0))
p.insert_htmlbox(pymupdf.Rect(60, 40, w - 60, 140),
                 "<p style='font-family:sans-serif;font-size:30px;font-weight:bold;color:#1b1b2e'>"
                 "Reading pack</p><p style='font-family:sans-serif;font-size:15px;color:#33335a'>"
                 "Coherent neutrino scattering: paper and scanned lecture notes</p>")
p.insert_htmlbox(pymupdf.Rect(60, 190, w - 60, 420),
                 "<p style='font-family:serif;font-size:14px'>Contents</p>"
                 "<ol style='font-family:serif;font-size:13px'>"
                 "<li>Y. Li, G. Herrera, P. Huber, <i>New physics versus quenching factors in "
                 "Coherent Neutrino Scattering</i>, JHEP 11 (2025) 022 (CC BY 4.0)</li>"
                 "<li>Scanned notes (photocopy)</li></ol>")
os.makedirs(os.path.join(ROOT, "demo"), exist_ok=True)
cov.save(os.path.join(ROOT, "demo", "cover.pdf"))
print("wrote test_pdfs/photocopy.pdf and demo/cover.pdf")
