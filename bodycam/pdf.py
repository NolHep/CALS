"""A PDF as simple HTML: its text in reading order, with the links in it.

Connecticut's inspector general publishes each case as a PDF. The recordings
open from the words "click here" in it.
"""

from __future__ import annotations

import ctypes
import html
import re
import threading
import unicodedata
from collections.abc import Iterator
from datetime import date

import pypdfium2
import pypdfium2.raw as pdfium

from .models import FeedError

_TURN = threading.Lock()  # PDFium works for one thread at a time.
PAGE_ENDS = "\f"


def as_html(data: bytes) -> str:
    """The day the file was made in a <time>, then the pages."""
    with _TURN:
        try:
            pdf = pypdfium2.PdfDocument(data)
        except pypdfium2.PdfiumError as exc:
            raise FeedError(f"source returned a PDF that cannot be read: {exc}") from exc
        try:
            made = _made(pdf.get_metadata_dict())
            pages = [_page(page) for page in pdf]
        finally:
            pdf.close()
    return (f'<time datetime="{made}"></time>' if made else "") + PAGE_ENDS.join(pages)


def _made(about: dict[str, str]) -> date | None:
    for name in ("ModDate", "CreationDate"):
        if m := re.match(r"D:(\d{4})(\d\d)(\d\d)", about.get(name, "")):
            try:
                return date(*map(int, m.groups()))
            except ValueError:
                pass
    return None


def _links(page: pypdfium2.PdfPage) -> Iterator[tuple[str, pdfium.FS_RECTF]]:
    position, link = ctypes.c_int(0), pdfium.FPDF_LINK()
    while pdfium.FPDFLink_Enumerate(page, position, link):
        action, corners = pdfium.FPDFLink_GetAction(link), pdfium.FS_RECTF()
        if not action or not pdfium.FPDFLink_GetAnnotRect(link, corners):
            continue
        if size := pdfium.FPDFAction_GetURIPath(page.pdf, action, None, 0):
            address = ctypes.create_string_buffer(size)
            pdfium.FPDFAction_GetURIPath(page.pdf, action, address, size)
            yield address.value.decode("utf-8", "replace"), corners


# A few reports are set in a font whose joined letters say nothing about what
# they stand for. It is nearly always "ti", as in "investiga\ufffdon". Of "tt" one
# letter is left.
_LOST = [(re.compile(pattern), letters) for pattern, letters in (
    ("(?<=Har)\ufffd(?=ord)", "tf"),
    (r"(?<=\b[GgLlSsBb]e)\ufffd(?=ng)|(?<=\b[SsHh]i)\ufffd(?=ng)|(?<=\b[Aa])\ufffd(?=re\b)", "tti"),
    (r"(?<=\b[Ll]e)\ufffd(?!\w)|(?<=[Aa])\ufffd(?=er)|(?<=\b[Oo])\ufffd(?=en)|(?<=\b[Ll]i)\ufffd|(?<=[Ss]hi)\ufffd|(?<=\b[Ff]i)\ufffd(?=een)", "ft"),
    ("\ufffd", "ti"),
    (r"(?<=\b[Aa])t(?=emp|en[dt]|ack|orn)|(?<=[dbmsr]mi)t(?=ed\b|ing\b)|(?<=\b[Ll]i)t(?=le\b)|(?<=\b[Mm]a)t(?=er)|(?<=\bwri)t(?=en\b)"
     r"|(?<=\bta)t(?=oo)|(?<=Ouelle)t(?=e)|(?<=Wolco)t\b|(?<=chuse)t(?=s)", "tt"),
)]


def _clean(text: str) -> str:
    # Joined letters are one character in some fonts, as in "O\ufb03cer", and
    # PDFium has its own sign for a hyphen at the end of a line.
    text = re.sub("(?:\ufffe|\x02)\\s*", "-", unicodedata.normalize("NFKC", text))
    if "\ufffd" in text:
        for lost, letters in _LOST:
            text = lost.sub(letters, text)
    return html.escape(re.sub(r"[\x00-\x08\x0b-\x1f]+", " ", text.replace("\r\n", "\n")))


def _page(page: pypdfium2.PdfPage) -> str:
    text_page = page.get_textpage()
    count = text_page.count_chars()
    text = text_page.get_text_range() if count > 0 else ""
    links = list(_links(page))
    marks: list[tuple[int, int, str]] = []
    if links and len(text) == count:
        # A PDF says where a link is, not which words it covers.
        middles = []
        for n in range(count):
            left, right, bottom, top = (ctypes.c_double() for _ in range(4))
            pdfium.FPDFText_GetCharBox(text_page, n, left, right, bottom, top)
            middles.append(((left.value + right.value) / 2, (bottom.value + top.value) / 2))
        for address, box in links:
            (left, right), (low, high) = sorted((box.left, box.right)), sorted((box.bottom, box.top))
            inside = [n for n, (x, y) in enumerate(middles) if left <= x <= right and low <= y <= high and not text[n].isspace()]
            if inside:
                marks.append((inside[0], inside[-1] + 1, address))
    out, done = [], 0
    for begin, end, address in sorted(marks):
        if begin >= done:
            out += [_clean(text[done:begin]), f'<a href="{html.escape(address)}">{_clean(text[begin:end])}</a>']
            done = end
    return "".join([*out, _clean(text[done:])])
