"""Creating, finding, moving and editing PDF annotations.

Input coordinates are display coordinates (see textlayout); they are
converted to the unrotated page space PyMuPDF expects for annotations.
Everything is saved as standard PDF annotations, so other readers
(Acrobat, Edge, Chrome, Preview) show them too.
"""
from __future__ import annotations

import math

import pymupdf

from .docmodel import PdfDoc
from .textlayout import Char

MARKUP = {"highlight", "underline", "strikeout"}
SHAPES = {"Ink", "Polygon", "PolyLine", "Line", "Square", "Circle"}


def _rgb(qcolor_tuple):
    return tuple(max(0.0, min(1.0, v)) for v in qcolor_tuple[:3])


def markup_quads(doc: PdfDoc, pno: int, kind: str, sel: list[Char]):
    """Quads for highlight/underline/strikeout, one per visual row.

    Each row's quad is built from the baseline of its plain text only, so
    the line MuPDF (and other viewers) draw from it is perfectly straight
    no matter how much inline math the row contains.

    MuPDF's appearance for a quad of height h:
      underline at bottom - h/7, strikeout at bottom - 3h/7, width h/16.
    """
    pt = doc.text(pno)
    rows = pt.straight_rows(sel)
    quads = []
    for r in rows:
        s = r.size
        if kind == "underline":
            bot = r.underline_y() + s / 7
            top = bot - s
        elif kind == "strikeout":
            mid = r.base - 0.25 * s
            bot = mid + 3 * s / 7
            top = bot - s
        else:
            top = r.base - 0.80 * s
            bot = r.base + 0.24 * s
        quads.append(pymupdf.Rect(r.x0, top, r.x1, bot).quad)
    quads += pt.vertical_quads(sel)
    return quads


def add_markup(doc: PdfDoc, pno: int, kind: str, sel: list[Char], color, author: str,
               comment: str = ""):
    if not sel:
        return None
    quads = markup_quads(doc, pno, kind, sel)
    if not quads:
        return None
    text = doc.text(pno).text_of(sel)
    with doc.op(kind, [pno]):
        page = doc.page(pno)
        quads = [doc.to_page(page, q) for q in quads]
        if kind == "highlight":
            a = page.add_highlight_annot(quads=quads)
        elif kind == "underline":
            a = page.add_underline_annot(quads=quads)
        else:
            a = page.add_strikeout_annot(quads=quads)
        a.set_colors(stroke=_rgb(color))
        a.set_info(title=author, content=comment, subject=text[:200])
        a.update()
        return a.xref


def add_ink(doc: PdfDoc, pno: int, strokes, color, width, author, opacity=1.0,
            blend=None):
    with doc.op("pen", [pno]):
        page = doc.page(pno)
        pts = [[tuple(doc.to_page(page, pymupdf.Point(p))) for p in s] for s in strokes]
        a = page.add_ink_annot(pts)
        a.set_colors(stroke=_rgb(color))
        a.set_border(width=width)
        a.set_opacity(opacity)
        if blend:
            a.set_blendmode(blend)
        a.set_info(title=author)
        a.update()
        return a.xref


def pressure_outline(points, widths):
    """Closed outline of a variable-width stroke (points with pressure)."""
    n = len(points)
    if n < 2:
        x, y = points[0]
        r = widths[0] / 2
        return [(x + r * math.cos(t), y + r * math.sin(t))
                for t in [i * math.pi / 8 for i in range(16)]]
    left, right = [], []
    for i in range(n):
        x0, y0 = points[max(i - 1, 0)]
        x1, y1 = points[min(i + 1, n - 1)]
        dx, dy = x1 - x0, y1 - y0
        L = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / L, dx / L
        r = widths[i] / 2
        x, y = points[i]
        left.append((x + nx * r, y + ny * r))
        right.append((x - nx * r, y - ny * r))
    # round caps
    def cap(center, a, b, steps=6):
        cx, cy = center
        a0 = math.atan2(a[1] - cy, a[0] - cx)
        r = math.hypot(a[0] - cx, a[1] - cy)
        return [(cx + r * math.cos(a0 - math.pi * k / steps),
                 cy + r * math.sin(a0 - math.pi * k / steps)) for k in range(1, steps)]
    out = left + cap(points[-1], left[-1], right[-1]) + right[::-1] + \
        cap(points[0], right[0], left[0])
    return out


def add_pressure_stroke(doc: PdfDoc, pno: int, points, widths, color, author, opacity=1.0):
    outline = pressure_outline(points, widths)
    with doc.op("pen", [pno]):
        page = doc.page(pno)
        pts = [tuple(doc.to_page(page, pymupdf.Point(p))) for p in outline]
        a = page.add_polygon_annot(pts)
        c = _rgb(color)
        a.set_colors(stroke=c, fill=c)
        a.set_border(width=0)
        a.set_opacity(opacity)
        a.set_info(title=author, subject="Pen stroke")
        a.update()
        return a.xref


def add_shape(doc: PdfDoc, pno: int, kind: str, p0, p1, color, width, author):
    with doc.op(kind, [pno]):
        page = doc.page(pno)
        P0 = doc.to_page(page, pymupdf.Point(p0))
        P1 = doc.to_page(page, pymupdf.Point(p1))
        if kind in ("line", "arrow"):
            a = page.add_line_annot(P0, P1)
            if kind == "arrow":
                a.set_line_ends(pymupdf.PDF_ANNOT_LE_NONE, pymupdf.PDF_ANNOT_LE_OPEN_ARROW)
        else:
            r = pymupdf.Rect(P0, P1).normalize()
            a = page.add_rect_annot(r) if kind == "rect" else page.add_circle_annot(r)
        a.set_colors(stroke=_rgb(color))
        a.set_border(width=width)
        a.set_info(title=author)
        a.update()
        return a.xref


def add_note(doc: PdfDoc, pno: int, p, text, color, author):
    with doc.op("note", [pno]):
        page = doc.page(pno)
        P = doc.to_page(page, pymupdf.Point(p))
        a = page.add_text_annot(P, text, icon="Comment")
        a.set_colors(stroke=_rgb(color))
        a.set_info(title=author, content=text)
        a.update()
        return a.xref


def add_textbox(doc: PdfDoc, pno: int, rect, text, color, fontsize, author):
    with doc.op("text box", [pno]):
        page = doc.page(pno)
        r = doc.to_page(page, pymupdf.Rect(rect)).normalize()
        a = page.add_freetext_annot(r, text, fontsize=fontsize, fontname="helv",
                                    text_color=_rgb(color), rotate=page.rotation)
        a.set_info(title=author)
        a.update()
        return a.xref


# ------------------------------------------------------------------ query
def annot_by_xref(page: pymupdf.Page, xref: int):
    for a in page.annots():
        if a.xref == xref:
            return a
    return None


def _seg_dist(p, a, b):
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    L2 = dx * dx + dy * dy
    t = 0 if L2 == 0 else max(0, min(1, ((px - ax) * dx + (py - ay) * dy) / L2))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def _point_in_poly(p, poly):
    x, y = p
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0 + 1e-12) + x0:
            inside = not inside
    return inside


def hit_annot(doc: PdfDoc, pno: int, p, tol, shapes_only=False):
    """xref of the topmost annotation under display point p."""
    page = doc.page(pno)
    P = tuple(doc.to_page(page, pymupdf.Point(p)))
    found = None
    for a in page.annots():
        t = a.type[1]
        if shapes_only and t not in SHAPES and t != "FreeText":
            continue
        r = a.rect
        if not (r.x0 - tol <= P[0] <= r.x1 + tol and r.y0 - tol <= P[1] <= r.y1 + tol):
            continue
        w = (a.border.get("width") or 1) / 2
        if t == "Ink":
            hit = any(_seg_dist(P, s[i], s[i + 1]) <= w + tol
                      for s in a.vertices for i in range(len(s) - 1)) or \
                any(len(s) == 1 and math.dist(P, s[0]) <= w + tol for s in a.vertices)
        elif t == "Polygon":
            v = a.vertices
            hit = _point_in_poly(P, v) or any(
                _seg_dist(P, v[i], v[(i + 1) % len(v)]) <= w + tol for i in range(len(v)))
        elif t in ("Line", "PolyLine"):
            v = a.vertices
            hit = any(_seg_dist(P, v[i], v[i + 1]) <= w + tol for i in range(len(v) - 1))
        elif t in ("Square", "Circle"):
            inner = pymupdf.Rect(r.x0 + w + tol, r.y0 + w + tol, r.x1 - w - tol, r.y1 - w - tol)
            hit = not inner.contains(pymupdf.Point(P)) or bool(a.colors.get("fill"))
        elif t in ("Highlight", "Underline", "StrikeOut", "Squiggly"):
            v = a.vertices
            hit = False
            for i in range(0, len(v) - 3, 4):
                q = pymupdf.Quad(v[i], v[i + 1], v[i + 2], v[i + 3])
                if q.rect + (-tol, -tol, tol, tol) and (q.rect + (-tol, -tol, tol, tol)).contains(pymupdf.Point(P)):
                    hit = True
                    break
        else:
            hit = True
        if hit:
            found = a.xref  # later annotations are on top
    return found


def annot_display_rect(doc: PdfDoc, pno: int, xref: int):
    page = doc.page(pno)
    a = annot_by_xref(page, xref)
    if a is None:
        return None
    return doc.to_display(page, a.rect)


def delete_annots(doc: PdfDoc, pno: int, xrefs):
    xrefs = set(xrefs)
    if not xrefs:
        return
    with doc.op("delete", [pno]):
        page = doc.page(pno)
        for a in list(page.annots()):
            if a.xref in xrefs:
                page.delete_annot(a)


def _fmt(nums):
    return " ".join(f"{v:g}" for v in nums)


def move_annots(doc: PdfDoc, pno: int, xrefs, dx, dy):
    """Translate annotations by a display-space delta."""
    xrefs = set(xrefs)
    with doc.op("move", [pno]):
        page = doc.page(pno)
        # delta in unrotated page space, then in PDF user space (y up)
        d = pymupdf.Point(dx, dy)
        if page.rotation:
            d = d * pymupdf.Matrix(page.derotation_matrix.a, page.derotation_matrix.b,
                                   page.derotation_matrix.c, page.derotation_matrix.d, 0, 0)
        ux, uy = d.x, -d.y
        pdoc = page.parent
        for a in list(page.annots()):
            if a.xref not in xrefs:
                continue
            t = a.type[1]
            x = a.xref

            def shift_array(key, stride=2, nested=False):
                kind, val = pdoc.xref_get_key(x, key)
                if kind != "array":
                    return
                if nested:
                    inner = val.strip()[1:-1]
                    parts = []
                    for chunk in inner.split("]"):
                        chunk = chunk.replace("[", "").strip()
                        if not chunk:
                            continue
                        nums = [float(v) for v in chunk.split()]
                        nums = [v + (ux if i % 2 == 0 else uy) for i, v in enumerate(nums)]
                        parts.append("[" + _fmt(nums) + "]")
                    pdoc.xref_set_key(x, key, "[" + " ".join(parts) + "]")
                else:
                    nums = [float(v) for v in val.strip()[1:-1].split()]
                    nums = [v + (ux if i % 2 == 0 else uy) for i, v in enumerate(nums)]
                    pdoc.xref_set_key(x, key, "[" + _fmt(nums) + "]")

            if t == "Ink":
                shift_array("InkList", nested=True)
            elif t in ("Polygon", "PolyLine"):
                shift_array("Vertices")
            elif t == "Line":
                shift_array("L")
            elif t in ("Highlight", "Underline", "StrikeOut", "Squiggly"):
                shift_array("QuadPoints")
            shift_array("Rect")
            kind, _ = pdoc.xref_get_key(x, "RD")
            # Popup position follows automatically when the viewer opens it.
            a2 = annot_by_xref(page, x)
            if a2 is not None:
                a2.update()


def set_annot_content(doc: PdfDoc, pno: int, xref: int, text: str):
    with doc.op("comment", [pno]):
        page = doc.page(pno)
        a = annot_by_xref(page, xref)
        if a is None:
            return
        a.set_info(content=text)
        a.update()


def set_annot_color(doc: PdfDoc, pno: int, xref: int, color):
    with doc.op("color", [pno]):
        page = doc.page(pno)
        a = annot_by_xref(page, xref)
        if a is None:
            return
        t = a.type[1]
        c = _rgb(color)
        if t == "FreeText":
            a.update(text_color=c)
        else:
            if t == "Polygon" and a.colors.get("fill"):
                a.set_colors(stroke=c, fill=c)
            else:
                a.set_colors(stroke=c)
            a.update()


def all_annotations(doc: PdfDoc):
    """(pno, xref, type, author, content, subject) for the comments panel."""
    out = []
    for pno in range(doc.page_count):
        page = doc.page(pno)
        for a in page.annots():
            t = a.type[1]
            if t in ("Popup", "Link", "Widget"):
                continue
            info = a.info
            out.append((pno, a.xref, t, info.get("title", ""), info.get("content", ""),
                        info.get("subject", ""), tuple(a.rect)))
    return out
