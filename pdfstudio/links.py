"""PDF hyperlinks: where they are on the page and where they lead."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass

import pymupdf

from .docmodel import PdfDoc

WEB_RE = re.compile(r"^(https?://|mailto:|www\.)", re.I)
DOMAIN_RE = re.compile(r"^[\w-]+(\.[\w-]+)+(/\S*)?$")
BLOCKED_EXT = {".exe", ".bat", ".cmd", ".com", ".js", ".vbs", ".ps1", ".msi", ".scr", ".lnk",
               ".hta", ".jar", ".reg", ".wsf"}


@dataclass
class Target:
    kind: str                 # "page", "web", "file", "unknown"
    page: int = -1
    y: float | None = None    # display y on the target page (None = top)
    url: str = ""
    path: str = ""

    def describe(self) -> str:
        if self.kind == "page":
            return f"Go to page {self.page + 1}"
        if self.kind == "web":
            return self.url
        if self.kind == "file":
            return f"Open file: {self.path}"
        return "Link"


def web_url(s: str) -> str | None:
    """Turn a link string into a browser URL if it looks like one."""
    s = (s or "").strip()
    if not s:
        return None
    if WEB_RE.match(s):
        return "https://" + s if s.lower().startswith("www.") else s
    # some PDFs (e.g. books) store web addresses as file links
    if DOMAIN_RE.match(s) and not os.path.splitext(s.split("/")[0])[1].lower() in (".pdf",):
        tld = s.split("/")[0].rsplit(".", 1)[-1].lower()
        if tld.isalpha() and 2 <= len(tld) <= 6 and tld not in ("pdf", "txt", "tex", "doc"):
            return "https://" + s
    return None


def page_links(doc: PdfDoc, pno: int):
    """[(display Rect, raw link dict)] for a page."""
    page = doc.page(pno)
    out = []
    try:
        for l in page.get_links():
            r = pymupdf.Rect(l["from"])
            if not r.is_empty:
                out.append((r, l))
    except Exception:
        pass
    return out


def resolve(doc: PdfDoc, link: dict) -> Target:
    kind = link.get("kind")
    if kind == pymupdf.LINK_URI:
        url = web_url(link.get("uri", "")) or link.get("uri", "")
        return Target("web", url=url)
    if kind in (pymupdf.LINK_GOTO, pymupdf.LINK_NAMED):
        pno = link.get("page", -1)
        to = link.get("to")
        if (pno is None or pno < 0) and link.get("nameddest"):
            try:
                pno, x, y = doc.doc.resolve_link("#" + link["nameddest"])[0], None, None
            except Exception:
                pno = -1
        if pno is None or pno < 0 or pno >= doc.page_count:
            return Target("unknown")
        y = None
        if to is not None and not (to.x == 0 and to.y == 0):
            page = doc.page(pno)
            # target points are in PDF space (y up); convert to display space
            p = pymupdf.Point(to) * page.transformation_matrix
            if page.rotation:
                p = p * page.rotation_matrix
            y = max(0.0, p.y)
        return Target("page", page=pno, y=y)
    if kind in (pymupdf.LINK_GOTOR, pymupdf.LINK_LAUNCH):
        f = link.get("file", "") or link.get("uri", "")
        url = web_url(f)
        if url:
            return Target("web", url=url)
        path = f if os.path.isabs(f) else os.path.join(os.path.dirname(doc.path), f)
        return Target("file", path=os.path.normpath(path), page=link.get("page", -1) or 0)
    return Target("unknown")


def is_safe_file(path: str) -> bool:
    return os.path.splitext(path)[1].lower() not in BLOCKED_EXT
