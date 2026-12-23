import base64
from io import BytesIO

from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools.pdf import (
    ArrayObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    PdfFileReader,
    PdfFileWriter,
    createStringObject,
)

from ..hooks import remember_what_was_kept
from .common import PanSignCase, SignerCase, sample_pdf, signature_png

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

    def signed(self):
        request = self.send(self.signer_a)
        values = {"signature": signature_png(), "text": "Ann"}
        request.signer_ids.action_sign(
            {
                key: dict(item, value=values.get(item["field_type"]))
                for key, item in request.signatory_data.items()
            }
        )
        self.assertEqual(request.state, "2_signed")
        self.assertFalse(request.pan_altered)
        return request

    def merge(self, gone, stays):
        self.env["base.partner.merge.automatic.wizard"]._merge(
            [gone.id, stays.id], stays
        )
        self.env.invalidate_all()
        self.assertFalse(gone.exists())

    def test_a_contact_that_was_merged_is_no_alteration(self):
        request = self.signed()
        self.merge(self.signer_a, self.signer_b)
        self.assertEqual(request.signer_ids.partner_id, self.signer_b)
        self.assertFalse(request.pan_altered)

    def test_another_signer_put_in_its_place_shows(self):
        request = self.signed()
        self.env.cr.execute(
            "UPDATE sign_oca_request_signer SET partner_id = %s WHERE id = %s",
            [self.signer_b.id, request.signer_ids.id],
        )
        self.env.invalidate_all()
        self.assertTrue(request.pan_altered)

    def test_another_value_after_a_merge_shows(self):
        request = self.signed()
        self.merge(self.signer_a, self.signer_b)
        self.env.cr.execute(
            "UPDATE sign_oca_request_signer SET signed_on = signed_on - interval "
            "'1 day' WHERE id = %s",
            [request.signer_ids.id],
        )
        self.env.invalidate_all()
        self.assertTrue(request.pan_altered)

    def test_a_document_that_was_kept_and_is_gone_shows(self):
        request = self.send(self.signer_a)
        self.env.cr.execute(
            "DELETE FROM ir_attachment WHERE res_model = 'sign.oca.request' "
            "AND res_id = %s AND res_field = 'pan_original_pdf'",
            [request.id],
        )
        self.env.invalidate_all()
        self.assertTrue(request.pan_altered)

    def test_upgrade_from_before_this_was_kept(self):
        """As 19.0.1.1.0 left it: no document as sent, and a contact merged since."""
        request = self.signed()
        self.merge(self.signer_a, self.signer_b)
        self.env.cr.execute(
            "DELETE FROM ir_attachment WHERE res_model = 'sign.oca.request' "
            "AND res_id = %s AND res_field = 'pan_original_pdf'",
            [request.id],
        )
        self.env.cr.execute(
            "UPDATE sign_oca_request SET pan_original_kept = NULL WHERE id = %s",
            [request.id],
        )
        self.env.cr.execute(
            "UPDATE sign_oca_request_signer SET pan_signed_partner = NULL WHERE id = %s",
            [request.signer_ids.id],
        )
        kept = self.send(self.signer_b)
        kept.pan_original_kept = False
        self.env.invalidate_all()
        remember_what_was_kept(self.env)
        self.env.invalidate_all()
        self.assertFalse(request.pan_altered)
        self.assertTrue(kept.pan_original_kept)


def with_signature_field(filled):
    writer = PdfFileWriter()
    writer.addPage(PdfFileReader(BytesIO(sample_pdf())).pages[0])
    field = DictionaryObject(
        {
            NameObject("/FT"): NameObject("/Sig"),
            NameObject("/T"): createStringObject("Signature1"),
        }
    )
    if filled:
        field[NameObject("/V")] = DictionaryObject(
            {NameObject("/Type"): NameObject("/Sig")}
        )
    # As in most files: the type on the parent, the box on the page below it.
    kid = DictionaryObject({NameObject("/Subtype"): NameObject("/Widget")})
    field[NameObject("/Kids")] = ArrayObject([kid])
    writer._root_object[NameObject("/AcroForm")] = DictionaryObject(
        {NameObject("/Fields"): ArrayObject([field])}
    )
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


@tagged("post_install", "-at_install")
class TestDigitallySigned(PanSignCase, TransactionCase):
    def upload(self, content):
        return self.send(
            self.signer_a,
            source="upload",
            upload=base64.b64encode(content),
            name="Signed before",
        )

    def test_a_document_with_a_digital_signature_is_not_sent(self):
        with self.assertRaisesRegex(UserError, "already has a digital signature"):
            self.upload(with_signature_field(True))

    def test_an_empty_signature_field_is_no_signature(self):
        self.assertEqual(self.upload(with_signature_field(False)).state, "0_sent")
