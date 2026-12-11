"""Character-level text layout for a page.

All coordinates here are *display* coordinates: the page as it is shown,
rotation applied, origin top-left, in PDF points.

The interesting part is `straight_rows`: it turns a text selection into
visual rows whose underline position comes only from the plain body text,
so inline equations (sub/superscripts, fractions, big operators) never
make an underline wobble.
"""
from __future__ import annotations

import re
import statistics
import weakref
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import pymupdf

MATH_FONT_HINTS = (
    "cmmi", "cmsy", "cmex", "cmbsy", "msam", "msbm", "eufm", "eurm", "eusm",
    "euex", "rsfs", "math", "symbol", "txsy", "txex", "txmi", "pxsy", "pxmi",
    "pxex", "ntxmi", "ntxsy", "ntxex", "esint", "wasy", "stmary", "bbm",
    "dsrom", "lmmi", "lmsy", "lmex", "mnsymbol", "stix", "cambria math",
)
CM_TEXT_HINTS = ("cmr", "cmbx", "cmti", "cmsl", "cmss", "cmtt", "cmcsc",
                 "lmroman", "lmr", "sfrm", "cmu ")
PUNCT = set(".,;:")


def clean_font(name: str) -> str:
    if "+" in name:
        name = name.split("+", 1)[1]
    return name.lower()


def is_math_font(name: str) -> bool:
    n = clean_font(name)
    return any(h in n for h in MATH_FONT_HINTS)


def is_cm_text_font(name: str) -> bool:
    n = clean_font(name)
    return any(n.startswith(h) or h in n for h in CM_TEXT_HINTS)


@dataclass(slots=True)
class Char:
    c: str
    x0: float
    y0: float
    x1: float
    y1: float
    ox: float          # origin (baseline point)
    oy: float
    font: str
    size: float
    color: int
    flags: int
    math: bool         # rendered in a math font (or a CM font in a non-CM doc)
    block: int
    line: int          # global line id
    horizontal: bool
    idx: int = 0
    tilt: float = 0.0  # text direction dy/dx (0 for normal PDFs; skewed OCR text layers)

    @property
    def cx(self):
        return (self.x0 + self.x1) / 2

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2

    @property
    def rect(self):
        return pymupdf.Rect(self.x0, self.y0, self.x1, self.y1)


@dataclass
class DocFonts:
    body_font: str = ""
    body_size: float = 10.0
    body_is_cm: bool = False

    def is_mathy_font(self, font: str) -> bool:
        if is_math_font(font):
            return True
        # In a Times/Helvetica paper, Computer Modern roman glyphs only
        # appear inside equations (digits, '=', '(', 'sin', ...).
        if not self.body_is_cm and is_cm_text_font(font):
            return True
        return False


def analyze_doc_fonts(doc: pymupdf.Document, max_pages: int = 12) -> DocFonts:
    cnt: Counter = Counter()
    n = doc.page_count
    # sample evenly: a book's first pages are front matter in other sizes
    pages = sorted({int(i * n / max_pages) for i in range(max_pages)}) if n > max_pages else range(n)
    for pno in pages:
        tp = display_textpage(doc[pno])
        for b in tp.extractRAWDICT()["blocks"]:
            for ln in b.get("lines", []):
                for s in ln["spans"]:
                    if is_math_font(s["font"]):
                        continue
                    n = sum(1 for ch in s["chars"] if ch["c"].strip())
                    cnt[(clean_font(s["font"]), round(s["size"], 1))] += n
    if not cnt:
        return DocFonts()
    (font, size), _ = cnt.most_common(1)[0]
    return DocFonts(font, size, is_cm_text_font(font))


def display_textpage(page: pymupdf.Page, flags: int | None = None) -> pymupdf.TextPage:
    """Text page in display (rotated) coordinates.

    `Page.get_textpage` temporarily un-rotates the page, which writes to the
    document and breaks the undo journal; the private call does not.
    """
    if flags is None:
        flags = (pymupdf.TEXT_PRESERVE_LIGATURES | pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_ACCURATE_BBOXES
                 | pymupdf.TEXT_MEDIABOX_CLIP)
    tp = pymupdf.TextPage(page._get_textpage(None, flags=flags, matrix=pymupdf.Matrix(1, 1)))
    tp.parent = weakref.proxy(page)
    return tp


@dataclass
class Row:
    x0: float
    x1: float
    base: float        # baseline y of the plain text
    size: float        # font size of the plain text
    anchored: bool     # True if the baseline came from plain text
    slope: float = 0.0  # baseline tilt (dy/dx); non-zero only for skewed scans

    def underline_y(self):
        return self.base + 0.13 * self.size

    def band(self, top_off, bot_off) -> pymupdf.Quad:
        """Quad from baseline+top_off to baseline+bot_off along the row,
        following the baseline tilt (a parallelogram for skewed scans)."""
        xc = (self.x0 + self.x1) / 2

        def y(x, off):
            return self.base + self.slope * (x - xc) + off
        return pymupdf.Quad(pymupdf.Point(self.x0, y(self.x0, top_off)),
                            pymupdf.Point(self.x1, y(self.x1, top_off)),
                            pymupdf.Point(self.x0, y(self.x0, bot_off)),
                            pymupdf.Point(self.x1, y(self.x1, bot_off)))


@dataclass
class _Frag:
    chars: list
    base: float
    size: float
    anchor: bool
    x0: float = 0
    x1: float = 0
    y0: float = 0
    y1: float = 0


class PageText:
    def __init__(self, page: pymupdf.Page, fonts: DocFonts):
        self.fonts = fonts
        self.chars: list[Char] = []
        self.lines: dict[int, list[Char]] = defaultdict(list)
        raw = display_textpage(page).extractRAWDICT()
        line_id = 0
        for bno, b in enumerate(raw["blocks"]):
            if b.get("type", 0) != 0:
                continue
            for ln in b["lines"]:
                horiz = abs(ln["dir"][1]) < 0.05 and ln["dir"][0] > 0  # up to ~3° of scan skew
                for s in ln["spans"]:
                    mathy = fonts.is_mathy_font(s["font"])
                    for ch in s["chars"]:
                        x0, y0, x1, y1 = ch["bbox"]
                        c = Char(ch["c"], x0, y0, x1, y1, ch["origin"][0], ch["origin"][1],
                                 s["font"], s["size"], s["color"], s["flags"], mathy,
                                 bno, line_id, horiz, len(self.chars),
                                 ln["dir"][1] / ln["dir"][0] if ln["dir"][0] else 0.0)
                        self.chars.append(c)
                        self.lines[line_id].append(c)
                line_id += 1
        # thin horizontal rules: fraction bars, square-root bars, underlines
        self.rules: list[tuple[float, float, float]] = []
        try:
            for d in page.get_cdrawings():
                r = pymupdf.Rect(d["rect"])
                if page.rotation:
                    r = r * page.rotation_matrix
                if r.height < 1.5 and 2 < r.width < 0.8 * page.rect.width:
                    self.rules.append((r.x0, r.x1, (r.y0 + r.y1) / 2))
        except Exception:
            pass
        self._frac_bars = None

    def fraction_bars(self):
        """Rules with glyphs right above *and* below them (not sqrt bars)."""
        if self._frac_bars is None:
            bars = []
            ink = [c for c in self.chars if c.c.strip()]
            for x0, x1, y in self.rules:
                s = self.fonts.body_size
                inside = [c for c in ink if x0 - 1 <= c.cx <= x1 + 1]
                above = any(y - 1.3 * s < c.y1 <= y + 0.5 for c in inside)
                below = any(y - 0.5 <= c.y0 < y + 1.3 * s for c in inside)
                if above and below:
                    bars.append((x0, x1, y))
            self._frac_bars = bars
        return self._frac_bars

    def _on_fraction(self, c: Char) -> bool:
        """Is c part of a numerator or denominator?"""
        s = max(c.size, 0.7 * self.fonts.body_size)
        for x0, x1, y in self.fraction_bars():
            if x0 - 1 <= c.cx <= x1 + 1 and (y - 1.3 * s < c.y1 <= y + 0.5 or
                                             y - 0.5 <= c.y0 < y + 1.3 * s):
                return True
        return False

    @staticmethod
    def _has_word(chars) -> bool:
        """Two or more adjacent letters in a text font: real words, not
        math variables (which some books set in Times-Italic too)."""
        run, prev = 0, None
        for c in chars:
            if c.c.isalpha() and not c.math:
                if run and c.x0 - prev.x1 < 0.25 * c.size and abs(c.oy - prev.oy) < 0.1 * c.size:
                    run += 1
                else:
                    run = 1
                if run >= 2:
                    return True
            else:
                run = 0
            prev = c
        return False

    # ------------------------------------------------------------------ hit
    def char_at(self, x, y, tol=3.0):
        best, bd = None, 1e9
        for c in self.chars:
            if not c.c.strip():
                continue
            dx = max(c.x0 - x, 0, x - c.x1)
            dy = max(c.y0 - y, 0, y - c.y1)
            d = dx * dx * 0.5 + dy * dy * 2  # prefer same row
            if d < bd:
                best, bd = c, d
        if best is None or bd > tol * tol * 40:
            return None
        return best

    def selection(self, p0, p1) -> list[Char]:
        a = self.char_at(*p0, tol=30)
        b = self.char_at(*p1, tol=30)
        if a is None or b is None:
            return []
        i, j = sorted((a.idx, b.idx))
        return self.chars[i:j + 1]

    def word_at(self, x, y) -> list[Char]:
        c = self.char_at(x, y)
        if c is None:
            return []
        ln = self.lines[c.line]
        k = ln.index(c)
        i = k
        while i > 0 and ln[i - 1].c.strip():
            i -= 1
        j = k
        while j + 1 < len(ln) and ln[j + 1].c.strip():
            j += 1
        return ln[i:j + 1]

    @staticmethod
    def text_of(chars: list[Char]) -> str:
        out, prev = [], None
        for c in chars:
            if prev is not None and c.line != prev.line:
                if out and out[-1].endswith("-"):
                    out[-1] = out[-1][:-1]
                elif not out or not out[-1].endswith((" ", "\n")):
                    out.append(" " if c.block == prev.block else "\n")
            out.append(c.c)
            prev = c
        return "".join(out).strip()

    # ------------------------------------------------------- straight rows
    def _frag(self, chars) -> _Frag | None:
        ink = [c for c in chars if c.c.strip()]
        if not ink:
            return None
        # Sub/superscripts are often set in the *text* font (e.g. the "2" in
        # g^2), so only full-size glyphs may define a baseline.
        maxsz = max(c.size for c in ink)
        full = [c for c in ink if c.size >= 0.85 * maxsz]
        plain = [c for c in full if not c.math]
        pool = plain or full
        sizes = Counter(round(c.size, 1) for c in pool)
        dom = max(sizes, key=lambda s: (sizes[s], s))
        core = [c for c in pool if abs(c.size - dom) <= 0.06 * dom + 0.1]
        base = statistics.median(c.oy for c in core)
        txt = "".join(c.c for c in ink)
        eq_number = bool(re.fullmatch(r"\(\s*[\w.\-–]{1,8}\s*\)", txt))
        anchor = (self._has_word(full) or eq_number) and \
            not all(self._on_fraction(c) for c in full)
        f = _Frag(ink, base, dom, anchor)
        f.x0 = min(c.x0 for c in ink)
        f.x1 = max(c.x1 for c in ink)
        f.y0 = min(c.y0 for c in ink)
        f.y1 = max(c.y1 for c in ink)
        return f

    def straight_rows(self, sel: list[Char]) -> list[Row]:
        """Group a selection into visual rows with one baseline each."""
        horiz = [c for c in sel if c.horizontal]
        by_line: dict[int, list[Char]] = defaultdict(list)
        for c in horiz:
            by_line[c.line].append(c)
        frags = [f for f in (self._frag(v) for v in by_line.values()) if f]
        if not frags:
            return []
        anchors = [f for f in frags if f.anchor]
        # reference size: dominant size of anchored text in the selection
        if anchors:
            w = Counter()
            for f in anchors:
                w[round(f.size, 1)] += len(f.chars)
            ref = max(w, key=lambda s: (w[s], s))
            small = [f for f in anchors if f.size < 0.8 * ref]
            anchors = [f for f in anchors if f.size >= 0.8 * ref]
        else:
            small = []
        others = [f for f in frags if not f.anchor] + small

        def gap_covered(row_frags, a0, a1, base, size):
            """Is the horizontal gap [a0, a1] bridged by other fragments?"""
            if a1 - a0 <= 1.5 * size:
                return True
            spans = sorted((f.x0, f.x1) for f in frags
                           if f.y1 > base - 1.3 * size and f.y0 < base + 0.7 * size)
            cur = a0
            for s0, s1 in spans:
                if s0 > cur + 1.5 * size:
                    if s0 >= a1:
                        break
                    return False
                cur = max(cur, s1)
                if cur >= a1 - 1.5 * size:
                    return True
            return cur >= a1 - 1.5 * size

        rows: list[list[_Frag]] = []
        meta: list[list[float]] = []  # base, size, x0, x1
        for f in anchors:
            placed = False
            for r, m in zip(rows, meta):
                base, size, x0, x1 = m
                if abs(f.base - base) > 0.35 * size:
                    continue
                if f.x0 >= x1:
                    ok = gap_covered(r, x1, f.x0, base, size)
                elif f.x1 <= x0:
                    ok = gap_covered(r, f.x1, x0, base, size)
                else:
                    ok = True
                if ok:
                    r.append(f)
                    m[2], m[3] = min(x0, f.x0), max(x1, f.x1)
                    placed = True
                    break
            if not placed:
                rows.append([f])
                meta.append([f.base, f.size, f.x0, f.x1])
        # recompute anchored baselines from all plain text in the row
        for r, m in zip(rows, meta):
            core = [c for f in r for c in f.chars
                    if not c.math and abs(c.size - m[1]) <= 0.06 * m[1] + 0.1]
            if core:
                m[0] = statistics.median(c.oy for c in core)

        # attach math-only fragments (fractions, sub/superscripts) to rows
        # whose text band they sit in; the rest are display equations.
        loose: list[_Frag] = []
        for f in others:
            best, bd = None, 1e9
            fcy = (f.y0 + f.y1) / 2
            for k, m in enumerate(meta):
                base, size, x0, x1 = m
                if f.x1 < x0 - 2 * size or f.x0 > x1 + 2 * size:
                    continue
                d = abs(fcy - (base - 0.3 * size))
                if d < 0.85 * size and d < bd:
                    best, bd = k, d
            if best is None:
                loose.append(f)
            else:
                rows[best].append(f)
                m = meta[best]
                m[2], m[3] = min(m[2], f.x0), max(m[3], f.x1)

        # cluster display-math fragments by vertical overlap (a fraction's
        # numerator, bar and denominator overlap the main line's extent)
        # union-find: pieces that sit side by side, or stack within a hair
        # of each other (numerator / main line / denominator / limits)
        parent = list(range(len(loose)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        # pieces attached to the same fraction bar (above, below or beside it)
        for bx0, bx1, by in self.fraction_bars():
            members = []
            for i, f in enumerate(loose):
                s_ = f.size
                over = min(f.x1, bx1) - max(f.x0, bx0) > 0 and \
                    (by - 1.3 * s_ < f.y1 <= by + 1 or by - 1 <= f.y0 < by + 1.3 * s_)
                beside = max(bx0 - f.x1, f.x0 - bx1) < 1.2 * s_ and \
                    f.y0 - 0.6 * s_ <= by <= f.y1 + 0.6 * s_
                if over or beside:
                    members.append(i)
            for i in members[1:]:
                parent[find(i)] = find(members[0])

        for i, f in enumerate(loose):
            for j in range(i):
                g = loose[j]
                sz = max(f.size, g.size)
                vo = min(f.y1, g.y1) - max(f.y0, g.y0)
                hgap = max(f.x0 - g.x1, g.x0 - f.x1)
                vgap = max(f.y0 - g.y1, g.y0 - f.y1)
                side = vo > 0.25 * min(f.y1 - f.y0, g.y1 - g.y0) and hgap < 4 * sz
                stack = vgap < 0.3 * sz and hgap < 1.0 * sz
                if side or stack:
                    parent[find(i)] = find(j)
        groups: dict[int, list[_Frag]] = defaultdict(list)
        for i, f in enumerate(loose):
            groups[find(i)].append(f)
        clusters = list(groups.values())

        def is_eq_number(r):
            txt = "".join(c.c for f in r for c in f.chars).strip()
            return bool(re.fullmatch(r"\(\s*[\w.\-–]{1,8}\s*\)", txt))

        out_extra = []
        extra_info = []
        for cl in clusters:
            # main math axis: the baseline shared by most full-size glyphs
            chars = [c for f in cl for c in f.chars]
            big = max(Counter(round(c.size) for c in chars).items(),
                      key=lambda kv: (kv[1], kv[0]))[0]
            # numerators, denominators and limits barely count
            def stacked_weight(c, frag):
                if self._on_fraction(c):
                    return 0.1
                for g in cl:
                    if g is frag:
                        continue
                    if min(c.x1, g.x1) - max(c.x0, g.x0) > 0.3 * (c.x1 - c.x0) and \
                            (g.y1 <= c.y0 + 1 or g.y0 >= c.y1 - 1):
                        return 0.3
                return 1.0
            votes = Counter()
            for f in cl:
                for c in f.chars:
                    if abs(c.size - big) <= 1:
                        votes[round(c.oy * 2) / 2] += stacked_weight(c, f)
            base = max(votes.items(), key=lambda kv: (kv[1], -kv[0]))[0]
            size = float(big)
            x0 = min(f.x0 for f in cl)
            x1 = max(f.x1 for f in cl)
            # merge with an anchored row on the same baseline: either its
            # equation number, or text that continues the equation
            merged = False
            for r, m in zip(rows, meta):
                if abs(m[0] - base) > 0.45 * max(size, m[1]):
                    continue
                gap = max(m[2] - x1, x0 - m[3], 0)
                if is_eq_number(r) or gap < 3 * m[1]:
                    if is_eq_number(r) and gap >= 3 * m[1]:
                        m[0], m[1] = base, size  # keep the equation's baseline
                    m[2], m[3] = min(m[2], x0), max(m[3], x1)
                    merged = True
                    break
            if not merged:
                out_extra.append(Row(x0, x1, base, size, False))
                extra_info.append((max(c.size for c in chars),
                                   sum(1 for c in chars if c.c.isalnum()), x1 - x0))

        out = [Row(m[2], m[3], m[0], m[1], True) for m in meta] + out_extra
        # Minor leftovers (a lone subscript, brace pieces, a short label under
        # a brace) join the nearest row instead of getting their own line.
        if len(out) > 1:
            ref = max(r.size for r in out)
            keep = []
            minor = []
            for r, info in zip(out, [None] * len(meta) + extra_info):
                if info is not None:
                    maxsz, alnum, width = info
                    if maxsz < 0.85 * ref or alnum == 0 or (alnum <= 3 and width < 3 * ref):
                        minor.append(r)
                        continue
                keep.append(r)
            for r in minor:
                best, bd = None, 1e9
                for k in keep:
                    if r.x1 < k.x0 - ref or r.x0 > k.x1 + ref:
                        continue
                    d = abs(r.base - k.base)
                    if d < 2.2 * ref and d < bd:
                        best, bd = k, d
                if best is None:
                    keep.append(r)
                else:
                    best.x0, best.x1 = min(best.x0, r.x0), max(best.x1, r.x1)
            out = keep
        # Skewed scans: rows follow the text direction recorded in the OCR
        # layer, so the line stays parallel to the tilted text. Normal PDFs
        # have direction exactly (1, 0), so their rows stay flat.
        plain = [c for c in horiz if c.c.strip() and not c.math and c.tilt]
        for r in out:
            near = [c for c in plain if r.x0 - 1 <= c.ox <= r.x1 + 1
                    and abs(c.oy - r.base) < 0.8 * r.size]
            if len(near) >= 3:
                tilts = sorted(c.tilt for c in near)
                slope = tilts[len(tilts) // 2]
                if 0.0005 < abs(slope) < 0.06:
                    mx = sum(c.ox for c in near) / len(near)
                    my = sum(c.oy for c in near) / len(near)
                    r.slope = slope
                    r.base = my + slope * ((r.x0 + r.x1) / 2 - mx)
        out.sort(key=lambda r: (r.base, r.x0))
        return out

    def vertical_quads(self, sel: list[Char]) -> list[pymupdf.Quad]:
        """Fallback for rotated/vertical text: one quad per line."""
        by_line: dict[int, list[Char]] = defaultdict(list)
        for c in sel:
            if not c.horizontal and c.c.strip():
                by_line[c.line].append(c)
        quads = []
        for v in by_line.values():
            r = pymupdf.Rect()
            for c in v:
                r |= c.rect
            quads.append(r.quad)
        return quads

    # ------------------------------------------------- equation detection
    def _mathy(self, c: Char) -> bool:
        if c.math:
            return True
        ch = c.c
        if not ch.strip() or ch in PUNCT:
            return False
        if ch.isalpha():
            return False
        return True  # digits, operators, brackets in a text font

    def equation_rect(self, x, y) -> pymupdf.Rect | None:
        """Bounding box of the equation under (x, y), or None."""
        seed = self.char_at(x, y, tol=6)
        if seed is None:
            return None
        size0 = self.fonts.body_size
        near = [c for c in self.chars if c.c.strip() and abs(c.cy - seed.cy) < 25 * size0]

        def sandwiched_word(c: Char):
            """Short text-font letter runs inside math: sin, log, exp, max."""
            ln = self.lines[c.line]
            k = ln.index(c)
            i = k
            while i > 0 and ln[i - 1].c.isalpha() and not ln[i - 1].math:
                i -= 1
            j = k
            while j + 1 < len(ln) and ln[j + 1].c.isalpha() and not ln[j + 1].math:
                j += 1
            if j - i + 1 > 4:
                return False
            left = ln[i - 1] if i > 0 else None
            right = ln[j + 1] if j + 1 < len(ln) else None
            okl = left is not None and (left.math or self._mathy(left)) and ln[i].x0 - left.x1 < 0.5 * c.size
            okr = right is not None and (right.math or self._mathy(right)) and right.x0 - ln[j].x1 < 0.5 * c.size
            return okl and okr or (okl and right is None) or (okr and left is None and i == 0)

        def joinable(c: Char):
            if self._mathy(c):
                return True
            if c.c.isalpha():
                return sandwiched_word(c)
            return c.c in PUNCT  # trimmed later if trailing

        if not joinable(seed) or (seed.c in PUNCT):
            return None

        # Inline math: keep the region inside the seed's text row, so it
        # can't spill onto the lines above and below.
        band = None
        best = None
        for ln in self.lines.values():
            plain = [c for c in ln if not c.math and c.c.isalpha()
                     and abs(c.size - size0) < 0.15 * size0]
            if len(plain) < 3 or not self._has_word(plain) or all(self._on_fraction(c) for c in plain):
                continue
            b = statistics.median(c.oy for c in plain)
            if ln[0].x0 > seed.x1 + 40 * size0 or ln[-1].x1 < seed.x0 - 40 * size0:
                continue
            d = abs(seed.cy - (b - 0.3 * size0))
            if d < 0.9 * size0 and (best is None or d < best):
                best, band = d, (b - 1.05 * size0, b + 0.45 * size0)
        if band is not None:
            near = [c for c in near if band[0] <= c.cy <= band[1]]

        region = [seed]
        inreg = {seed.idx}
        bars = self.fraction_bars()
        used_bars: set[int] = set()
        changed = True
        while changed:
            changed = False
            by0 = min(r.y0 for r in region)
            by1 = max(r.y1 for r in region)
            bx0 = min(r.x0 for r in region)
            bx1 = max(r.x1 for r in region)
            for c in near:
                if c.idx in inreg or not joinable(c):
                    continue
                s = max(c.size, size0)            # horizontal gaps
                sv = max(c.size, size0 * 0.7)     # vertical gaps
                # beside the equation's overall box (e.g. ")" after a fraction)
                vo_box = min(c.y1, by1) - max(c.y0, by0)
                hg_box = max(bx0 - c.x1, c.x0 - bx1)
                if vo_box > 0.5 * (c.y1 - c.y0) and hg_box < 0.6 * s:
                    region.append(c)
                    inreg.add(c.idx)
                    changed = True
                    bx0, bx1 = min(bx0, c.x0), max(bx1, c.x1)
                    by0, by1 = min(by0, c.y0), max(by1, c.y1)
                    continue
                for r in region:
                    # horizontal neighbour on overlapping vertical band
                    vo = min(c.y1, r.y1) - max(c.y0, r.y0)
                    hg = max(r.x0 - c.x1, c.x0 - r.x1)
                    if vo > 0.05 * min(c.y1 - c.y0, r.y1 - r.y0) and hg < 0.6 * s:
                        break
                    # vertical neighbour (fraction parts, limits, sub/sup)
                    ho = min(c.x1, r.x1) - max(c.x0, r.x0)
                    vg = max(r.y0 - c.y1, c.y0 - r.y1)
                    if ho > -0.15 * sv and vg < 0.3 * sv and (r.math or c.math or
                                                             r.c in "-—=" or c.c in "-—="):
                        break
                else:
                    continue
                region.append(c)
                inreg.add(c.idx)
                changed = True
            # a fraction bar touching the equation brings its whole fraction
            if region:
                bx0 = min(r.x0 for r in region)
                bx1 = max(r.x1 for r in region)
                by0 = min(r.y0 for r in region)
                by1 = max(r.y1 for r in region)
            for k, (fx0, fx1, fy) in enumerate(bars):
                if k in used_bars:
                    continue
                hg = max(fx0 - bx1, bx0 - fx1)
                if hg < 0.9 * size0 and by0 - 0.6 * size0 <= fy <= by1 + 0.6 * size0:
                    used_bars.add(k)
                    for c in near:
                        if c.idx in inreg:
                            continue
                        tol = 0.35 * size0
                        if fx0 - 1 <= c.cx <= fx1 + 1 and (fy - 1.6 * size0 < c.y1 <= fy + tol or
                                                           fy - tol <= c.y0 < fy + 1.6 * size0):
                            region.append(c)
                            inreg.add(c.idx)
                    changed = True
        # trim trailing/leading punctuation
        region.sort(key=lambda c: c.x0)
        while region and region[-1].c in PUNCT:
            region.pop()
        while region and region[0].c in PUNCT:
            region.pop(0)
        if not region:
            return None
        r = pymupdf.Rect()
        for c in region:
            r |= c.rect
        pad = 0.25 * size0
        return pymupdf.Rect(r.x0 - pad, r.y0 - 0.1 * size0, r.x1 + pad, r.y1 + 0.1 * size0)
