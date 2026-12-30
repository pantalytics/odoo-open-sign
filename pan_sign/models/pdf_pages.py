"""PDF pieces Sign Pro adds to a document: the signature page and the audit trail.

Both are drawn with reportlab, which Odoo already ships, so neither needs
wkhtmltopdf. Positions handed to sign_oca are percentages of the page, top
left origin, the way sign_oca stores them.
"""

import hashlib
import unicodedata
from io import BytesIO
from typing import NamedTuple

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Table, TableStyle

from odoo.exceptions import UserError
from odoo.tools.misc import file_path
from odoo.tools.pdf import (
    ArrayObject,
    NameObject,
    PdfReader,
    PdfWriter,
    generic,
)

# Where each signer's block sits on the signature page, in percent of the page.
PAGE_BLOCK_TOP = 22.0
PAGE_BLOCK_HEIGHT = 19.0
# The default value of a field that gets the day of signing.
DATE = "pan_date"
ALIGN = {"left": 0, "center": 1, "right": 2}
MAX_SIGNERS = 4


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def font():
    """Noto Sans, which Odoo ships: Helvetica has no Polish, Turkish or Greek."""
    name = "PanSignNoto"
    if name not in pdfmetrics.getRegisteredFontNames():
        path = file_path("web/static/fonts/sign/NotoSans-Reg.ttf")
        pdfmetrics.registerFont(TTFont(name, path))
    return name


# These turn the reading order around, so the page would say something else than the
# signer saw. Other invisible marks change nothing on paper and are left out.
TURNING = "\u202b\u202e\u2067"


def plain(text):
    """The text as it is printed: accents on their letter, no invisible marks."""
    return "".join(
        c
        for c in unicodedata.normalize("NFC", str(text or ""))
        if c in TURNING
        or not (unicodedata.category(c) == "Cf" or "\ufe00" <= c <= "\ufe0f")
    )


def unprintable(text):
    """The characters the font does not have: reportlab leaves them out silently."""
    known = pdfmetrics.getFont(font()).face.charToGlyph
    return [
        c
        for c in dict.fromkeys(plain(text))
        if not c.isspace() and (c in TURNING or ord(c) not in known)
    ]


def code(char):
    return f"U+{ord(char):04X}"


def shown(text):
    """For our own pages: a character the font does not have is there as its code."""
    text = " ".join(plain(text).split())
    for char in unprintable(text):
        text = text.replace(char, f"[{code(char)}]")
    return text


def page_count(pdf_bytes):
    return len(PdfReader(BytesIO(pdf_bytes)).pages)


class Sheet(NamedTuple):
    """A page as it is shown: the part that is left after cropping, turned.

    A field has its place on what the signer sees. What is drawn there goes through
    ``matrix`` to end on that place in the page itself.
    """

    left: float
    bottom: float
    right: float
    top: float
    turn: int

    @classmethod
    def of(cls, page):
        def corners(box):
            xs, ys = sorted((box[0], box[2])), sorted((box[1], box[3]))
            return [float(v) for v in (xs[0], ys[0], xs[1], ys[1])]

        media = corners(page.mediabox)
        crop = corners(page.cropbox)
        shown = [max(media[0], crop[0]), max(media[1], crop[1])]
        shown += [min(media[2], crop[2]), min(media[3], crop[3])]
        if shown[0] >= shown[2] or shown[1] >= shown[3]:
            shown = media
        return cls(*shown, int(page.get("/Rotate") or 0) % 360)

    @property
    def box(self):
        """The size of the page as it is shown, from zero."""
        width, height = self.right - self.left, self.top - self.bottom
        if self.turn in (90, 270):
            width, height = height, width
        return generic.RectangleObject([0, 0, width, height])

    @property
    def matrix(self):
        return {
            90: (0, 1, -1, 0, self.right, self.bottom),
            180: (-1, 0, 0, -1, self.right, self.top),
            270: (0, -1, 1, 0, self.left, self.top),
        }.get(self.turn, (1, 0, 0, 1, self.left, self.bottom))

    def place(self, drawn):
        """What was drawn on ``box``, ready to be merged into the page."""
        drawn.add_transformation(self.matrix)
        edges = [generic.FloatObject(v) for v in self[:4]]
        for name in ("/CropBox", "/TrimBox", "/BleedBox", "/ArtBox"):
            drawn.pop(name, None)
        drawn[NameObject("/MediaBox")] = ArrayObject(edges)
        return drawn


def sheets(pdf_bytes):
    return tuple(Sheet.of(page) for page in PdfReader(BytesIO(pdf_bytes)).pages)


def at(node, key, kind):
    """What is there, or nothing when that is empty, points nowhere or is something
    else than it should be."""
    try:
        found = node[key].get_object()
    except Exception:
        return kind()
    return found if isinstance(found, kind) else kind()


def digitally_signed(reader):
    """Whether a signature field is filled in. Writing on the pages would undo it."""
    form = at(at(reader.trailer, "/Root", dict), "/AcroForm", dict)
    # Kids have the type and the value of their parent, unless they have their own.
    waiting = [(at(form, "/Fields", list), "", None)]
    visited = {}
    while waiting:
        fields, kind, value = waiting.pop()
        for number in range(len(fields)):
            node = at(fields, number, dict)
            own_kind = at(node, "/FT", str) or kind
            own_value = at(node, "/V", dict) or value
            if own_kind == "/Sig" and own_value:
                return True
            seen = (id(node), own_kind, bool(own_value))
            if node and seen not in visited:
                visited[seen] = node
                waiting.append((at(node, "/Kids", list), own_kind, own_value))
    return False


def hides_layers(reader):
    """Whether some layers are switched off. Only the pages go into the signed document,
    not which layer is off, so what nobody saw at signing would be in it."""
    layers = at(at(reader.trailer, "/Root", dict), "/OCProperties", dict)
    default = at(layers, "/D", dict)
    return bool(at(default, "/OFF", list)) or at(default, "/BaseState", str) == "/OFF"


def is_adobe_form(reader):
    """A form of Adobe LiveCycle: its only page says to open it in Adobe Reader."""
    root = at(reader.trailer, "/Root", dict)
    form = at(root, "/AcroForm", dict)
    return "/XFA" in form and (
        "/NeedsRendering" in root or not at(form, "/Fields", list)
    )


def check_writable(env, pdf_bytes, numbers):
    """Put something on these pages, as signing does: a page can be fine to look at and
    have content that cannot be read here, and then nobody could sign."""
    buf = BytesIO()
    can = canvas.Canvas(buf, pagesize=A4)
    can.showPage()
    can.save()
    writer = PdfWriter()
    try:
        for number, page in enumerate(PdfReader(BytesIO(pdf_bytes)).pages, 1):
            if number in numbers:
                # Twice: the next field reads what the one before wrote.
                page.mergePage(PdfReader(buf).pages[0])
                page.mergePage(PdfReader(buf).pages[0])
            writer.addPage(page)
        writer.write(BytesIO())
    except Exception as error:
        raise UserError(
            env._(
                "Nothing can be written on this PDF. Print it to a new PDF, or sign on a page added at the end."
            )
        ) from error


def checked_page_count(env, pdf_bytes):
    """The pages of a PDF that can be signed, or an error the sender can act on."""
    if pdf_bytes[:1024].find(b"%PDF-") < 0:
        raise UserError(env._("This file is not a PDF."))
    try:
        reader = PdfReader(BytesIO(pdf_bytes))
        pages = 0 if reader.is_encrypted else len(reader.pages)
    except Exception:
        pages = 0
    if not pages:
        raise UserError(
            env._("This PDF is damaged or has a password. Save it again without one.")
        )
    if digitally_signed(reader):
        raise UserError(env._("This PDF already has a digital signature."))
    if hides_layers(reader):
        raise UserError(
            env._("This PDF has layers that are switched off. Print it to a new PDF.")
        )
    if is_adobe_form(reader):
        raise UserError(
            env._("Only Adobe Reader can show this form. Print it to a new PDF there.")
        )
    return pages


def drawing(box, paint):
    """A page of this size with what ``paint`` puts on it."""
    buf = BytesIO()
    can = canvas.Canvas(buf, pagesize=(float(box.width), float(box.height)))
    paint(can)
    can.save()
    return PdfReader(buf).pages[0]


def place_of(item, box):
    """Left, bottom, width and height of a field on a page of this size."""
    wide, high = float(box.width), float(box.height)
    return (
        item["position_x"] / 100 * wide,
        (100 - item["position_y"] - item["height"]) / 100 * high,
        item["width"] / 100 * wide,
        item["height"] / 100 * high,
    )


def page_layout(index):
    """The three fields of signer ``index`` on the signature page."""
    top = PAGE_BLOCK_TOP + index * PAGE_BLOCK_HEIGHT
    return {
        "signature": {
            "position_x": 10,
            "position_y": top + 3,
            "width": 40,
            "height": 10,
        },
        "name": {"position_x": 56, "position_y": top + 3, "width": 34, "height": 4},
        "date": {"position_x": 56, "position_y": top + 9, "width": 34, "height": 4},
    }


def last_page_layout(index):
    """The three fields of signer ``index`` along the bottom of the last page."""
    left = 4 + index * 24
    return {
        "signature": {"position_x": left, "position_y": 80, "width": 22, "height": 8},
        "name": {"position_x": left, "position_y": 89, "width": 22, "height": 3},
        "date": {"position_x": left, "position_y": 93, "width": 22, "height": 3},
    }


def draw_on(pdf_bytes, drawings):
    """The PDF with something drawn on some of its pages. ``drawings`` is a dict of a
    page number and a function that gets a canvas and the size of the page as shown."""
    reader = PdfReader(BytesIO(pdf_bytes), strict=False)
    writer = PdfWriter()
    for number, page in enumerate(reader.pages, 1):
        if number in drawings:
            sheet = Sheet.of(page)
            width, height = float(sheet.box.width), float(sheet.box.height)
            buf = BytesIO()
            can = canvas.Canvas(buf, pagesize=(width, height))
            drawings[number](can, width, height)
            can.showPage()
            can.save()
            page.mergePage(sheet.place(PdfReader(buf).pages[0]))
        writer.addPage(page)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def bottom_line(pdf_bytes, text):
    """The PDF with a small line at the bottom of the first page, and where it is."""
    size, left, bottom = 6, 14, 6
    text = shown(text)
    placed = []

    def line(can, width, _height):
        fits = size * min(
            1, (width - 2 * left) / max(can.stringWidth(text, font(), size), 1)
        )
        can.setFont(font(), fits)
        can.setFillGray(0.35)
        can.drawString(left, bottom, text)
        placed.append(can.stringWidth(text, font(), fits))

    sheet = sheets(pdf_bytes)[0]
    result = draw_on(pdf_bytes, {1: line})
    a, b, c, d, e, f = sheet.matrix
    corners = [
        (a * x + c * y + e, b * x + d * y + f)
        for x, y in ((left, bottom - 2), (left + placed[0], bottom + size))
    ]
    xs, ys = zip(*corners, strict=True)
    return result, (min(xs), min(ys), max(xs), max(ys))


def draw_frames(pdf_bytes, frames):
    """A bracket at the left of each signature, open at the right so that nothing of the
    document is covered, with the words and the code on top: below is where the line to
    sign on is. ``frames`` is a list of (item, words, code)."""
    by_page = {}
    for item, words, code_ in frames:
        by_page.setdefault(item["page"], []).append((item, words, code_))
    size, gap, tick = 5, 2, 6

    def draw(found):
        def on(can, width, height):
            can.setStrokeGray(0.45)
            can.setFillGray(0.35)
            can.setLineWidth(0.7)
            can.setFont(font(), size)
            for item, words, code_ in found:
                left = max(item["position_x"] / 100 * width - gap, 1)
                bottom = (100 - item["position_y"] - item["height"]) / 100 * height
                bottom = max(bottom - gap, size / 2)
                top = (100 - item["position_y"]) / 100 * height + gap
                top = min(top, height - size)
                path = can.beginPath()
                path.moveTo(left + tick, top)
                path.lineTo(left + 2, top)
                path.curveTo(left, top, left, top, left, top - 2)
                path.lineTo(left, bottom + 2)
                path.curveTo(left, bottom, left, bottom, left + 2, bottom)
                path.lineTo(left + tick, bottom)
                can.drawPath(path)
                line = shown(f"{words}  {code_}...")
                can.drawString(left + tick + 1, top - size / 3, line)

        return on

    return draw_on(pdf_bytes, {page: draw(found) for page, found in by_page.items()})


def signature_page(title, signers, labels):
    """One A4 page with a labelled block per signer.

    ``signers`` is a list of names; ``labels`` holds the translated words
    (heading, intro, signature, name, date) so the page reads in the sender's
    language.
    """
    width, height = A4
    buf = BytesIO()
    can = canvas.Canvas(buf, pagesize=A4)
    can.setTitle(title)
    can.setFont(font(), 16)
    can.drawString(20 * mm, height - 25 * mm, labels["heading"])
    can.setFont(font(), 10)
    can.drawString(20 * mm, height - 33 * mm, shown(title)[:110])
    can.setFillGray(0.4)
    can.drawString(20 * mm, height - 40 * mm, labels["intro"][:120])
    can.setFillGray(0)
    for index, name in enumerate(signers):
        layout = page_layout(index)
        top_pt = height * (1 - (PAGE_BLOCK_TOP + index * PAGE_BLOCK_HEIGHT) / 100)
        can.setFont(font(), 11)
        can.drawString(width * 0.10, top_pt - 4, shown(name)[:60])
        can.setFont(font(), 8)
        can.setFillGray(0.4)
        for key in ("signature", "name", "date"):
            box = layout[key]
            x = width * box["position_x"] / 100
            y_bottom = height * (1 - (box["position_y"] + box["height"]) / 100)
            can.line(x, y_bottom - 1, x + width * box["width"] / 100, y_bottom - 1)
            can.drawString(x, y_bottom - 10, labels[key])
        can.setFillGray(0)
    can.showPage()
    can.save()
    return buf.getvalue()


def audit_trail_page(heading, facts, signers, events, labels):
    """The audit trail, appended after the signed document.

    ``facts`` is a list of (label, value) about the request, ``signers`` a list
    of rows (name, email, signed on, IP, user agent) and ``events`` a list of
    rows (date, event, who, IP). Values are escaped here.
    """
    buf = BytesIO()
    can = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    margin = 15 * mm
    usable = width - 2 * margin
    small = ParagraphStyle("pan_small", fontName=font(), fontSize=7, leading=9)
    bold = ParagraphStyle("pan_bold", parent=small, fontName=font())

    def para(text, style=small):
        text = shown(text)
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return Paragraph(text, style)

    style = TableStyle(
        [
            ("GRID", (0, 0), (-1, -1), 0.3, (0.75, 0.75, 0.75)),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("BACKGROUND", (0, 0), (-1, 0), (0.94, 0.94, 0.94)),
        ]
    )
    y = height - margin

    def new_page():
        can.showPage()
        return height - margin

    def draw(flowable, y):
        _w, h = flowable.wrap(usable, height)
        if y - h < margin:
            y = new_page()
        # Long addresses can make thirty rows higher than a page.
        while y - h < margin and len(parts := flowable.split(usable, y - margin)) > 1:
            _w, h = parts[0].wrap(usable, height)
            parts[0].drawOn(can, margin, y - h)
            y, flowable = new_page(), parts[1]
            _w, h = flowable.wrap(usable, height)
        flowable.drawOn(can, margin, y - h)
        return y - h - 6 * mm

    can.setFont(font(), 15)
    can.drawString(margin, y - 12, heading)
    y -= 22
    fact_table = Table(
        [[para(k, bold), para(v)] for k, v in facts],
        colWidths=[usable * 0.28, usable * 0.72],
    )
    fact_table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP")]))
    y = draw(fact_table, y)

    signer_rows = [[para(h, bold) for h in labels["signer_header"]]]
    signer_rows += [[para(c) for c in row] for row in signers]
    signer_table = Table(
        signer_rows,
        colWidths=[usable * f for f in (0.18, 0.22, 0.18, 0.12, 0.30)],
        repeatRows=1,
    )
    signer_table.setStyle(style)
    y = draw(signer_table, y)

    header = [para(h, bold) for h in labels["event_header"]]
    rows = [[para(c) for c in row] for row in events]
    # A long log does not fit on one page: draw it in chunks that each do.
    for start in range(0, max(len(rows), 1), 30):
        event_table = Table(
            [header] + rows[start : start + 30],
            colWidths=[usable * f for f in (0.22, 0.2, 0.38, 0.2)],
            repeatRows=1,
        )
        event_table.setStyle(style)
        y = draw(event_table, y)
    can.setFont(font(), 7)
    can.setFillGray(0.4)
    can.drawString(margin, margin / 2, labels["footer"][:160])
    can.showPage()
    can.save()
    return buf.getvalue()


def cut(pdf_bytes, first, last):
    """These pages on their own, as they are."""
    reader = PdfReader(BytesIO(pdf_bytes))
    writer = PdfWriter()
    for page in reader.pages[first - 1 : last]:
        writer.addPage(page)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()
