import base64
from io import BytesIO

from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools.pdf import (
    ArrayObject,
    NameObject,
    NumberObject,
    PdfFileReader,
    PdfFileWriter,
)

from .common import PanSignCase, SignerCase, sample_pdf

LEFT, BOTTOM, RIGHT, TOP = 50, 30, 350, 630
# From a point on the paper to the place where the reader sees it, from the top left.
SEEN = {
    0: lambda x, y: (x - LEFT, TOP - y),
    90: lambda x, y: (y - BOTTOM, x - LEFT),
    180: lambda x, y: (RIGHT - x, y - BOTTOM),
    270: lambda x, y: (TOP - y, RIGHT - x),
}


def odd_page(turn):
    """A page that does not start at zero, is cropped, and is shown turned."""
    page = PdfFileReader(BytesIO(sample_pdf())).pages[0]

    def box(*edges):
        return ArrayObject([NumberObject(v) for v in edges])

    page[NameObject("/MediaBox")] = box(-20, -10, 500, 800)
    page[NameObject("/CropBox")] = box(LEFT, BOTTOM, RIGHT, TOP)
    page[NameObject("/Rotate")] = NumberObject(turn)
    writer = PdfFileWriter()
    writer.addPage(page)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


@tagged("post_install", "-at_install")
class TestPages(SignerCase, HttpCase):
    def test_a_field_is_drawn_where_the_signer_saw_it(self):
        for turn, seen in SEEN.items():
            with self.subTest(turn=turn):
                type(self).pdf_attachment = self.env["ir.attachment"].create(
                    {
                        "name": "turned.pdf",
                        "raw": odd_page(turn),
                        "mimetype": "application/pdf",
                        "res_model": "res.partner",
                        "res_id": self.record.id,
                    }
                )
                request = self.send(self.signer_a, placement="last_page")
                self.sign(request.signer_ids, {"text": {"value": "Marker"}})
                signed = PdfFileReader(BytesIO(base64.b64decode(request.data)))
                found = []

                def visit(operator, _operands, cm, tm):
                    if operator in (b"Tj", b"TJ"):
                        x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                        found.append(seen(x, y))

                # The page is empty, so the first text is the name of the signer.
                signed.pages[0].extract_text(visitor_operand_before=visit)
                self.assertTrue(found, "the text is not on the page")
                wide, high = (600, 300) if turn in (90, 270) else (300, 600)
                x, y = found[0]
                self.assertAlmostEqual(x / wide * 100, 4, delta=2)
                self.assertTrue(88 < y / high * 100 < 93, y / high * 100)


@tagged("post_install", "-at_install")
class TestAltered(PanSignCase, TransactionCase):
    def test_one_other_byte_in_the_document_shows(self):
        request = self.send(self.signer_a)
        self.assertFalse(request.pan_altered)
        attachment = (
            self.env["ir.attachment"]
            .sudo()
            .search(
                [
                    ("res_model", "=", request._name),
                    ("res_id", "=", request.id),
                    ("res_field", "=", "pan_original_pdf"),
                ]
            )
        )
        other = bytearray(attachment.raw)
        other[-1] ^= 1
        # Past Odoo, the way somebody with the database does it.
        self.env.cr.execute(
            "UPDATE ir_attachment SET store_fname = NULL, db_datas = %s WHERE id = %s",
            [bytes(other), attachment.id],
        )
        self.env.invalidate_all()
        self.assertIn("Document as sent", request.pan_altered)
