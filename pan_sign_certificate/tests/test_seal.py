import base64
from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import ec

from odoo import fields
from odoo.addons.pan_sign.models import pdf_pages
from odoo.addons.pan_sign.tests.common import SignerCase, sample_pdf
from odoo.addons.pan_sign.tests.test_rights import RightsCase
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import mute_logger
from odoo.tools.pdf import PdfReader

from .common import certificate, check, p12

SEAL = "odoo.addons.pan_sign_certificate.models"


def last_page(pdf):
    return " ".join(PdfReader(BytesIO(pdf)).pages[-1].extract_text().split())


class SealCase(SignerCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.root = certificate("Example Root")
        cls.pair = certificate("Acme Seal", issuer=cls.root)
        cls.certificate = cls.new_certificate(cls.pair, [cls.root[0]])
        cls.company.write(
            {"pan_seal": True, "pan_seal_certificate_id": cls.certificate.id}
        )

    @classmethod
    def new_certificate(cls, pair, chain=(), **values):
        return cls.env["certificate.certificate"].create(
            {
                "name": "Seal",
                "content": p12(pair, chain),
                "pkcs12_password": "secret",
                **values,
            }
        )

    def signed(self, **values):
        request = self.send(self.signer_a, **values)
        self.env.flush_all()
        self.sign(request.signer_ids)
        request.invalidate_recordset()
        self.assertEqual(request.state, "2_signed")
        return request

    def actions(self, request):
        return (
            self.env["sign.oca.request.log"]
            .search([("request_id", "=", request.id)], order="id")
            .mapped("action")
        )


@tagged("post_install", "-at_install")
class TestSeal(SealCase, HttpCase):
    def test_the_finished_document_is_sealed(self):
        request = self.signed()
        pdf = request.pan_signed_attachment_id.raw
        found = check(pdf)
        self.assertEqual(
            {c.serial_number for c in found},
            {self.pair[0].serial_number, self.root[0].serial_number},
        )
        # The hash is of the file as everybody has it, with the seal.
        self.assertEqual(request.pan_file_hash, pdf_pages.sha256(pdf))
        self.assertEqual(base64.b64decode(request.pan_signed_pdf), pdf)
        self.assertIn("Acme Seal", request.pan_sealed_with)
        self.assertIn("pan_sealed", self.actions(request))
        text = last_page(pdf)
        self.assertIn("Digital seal", text)
        self.assertIn(str(self.pair[0].serial_number), text.replace(" ", ""))
        self.assertIn("not an advanced or qualified signature", text)
        self.assertIn("Simple electronic signature", text)

    def test_a_line_on_the_first_page(self):
        self.company.pan_seal_visible = True
        pdf = self.signed().pan_signed_attachment_id.raw
        check(pdf)
        page = PdfReader(BytesIO(pdf)).pages[0]
        self.assertIn("Digitally sealed by", page.extract_text())
        left, bottom, right, top = map(float, page["/Annots"][-1].get_object()["/Rect"])
        self.assertGreater(right - left, 100)
        self.assertGreater(top - bottom, 4)

    def test_off_is_as_it_was(self):
        self.company.pan_seal = False
        request = self.signed()
        pdf = request.pan_signed_attachment_id.raw
        self.assertNotIn(b"/ByteRange", pdf)
        self.assertNotIn("seal", last_page(pdf).lower())
        self.assertFalse({"pan_sealed", "pan_unsealed"} & set(self.actions(request)))

    def assertNotSealed(self, request, why):
        """Done as before, nothing claims a seal, and the sender knows."""
        pdf = request.pan_signed_attachment_id.raw
        self.assertNotIn(b"/ByteRange", pdf)
        self.assertNotIn("Digital seal", last_page(pdf))
        self.assertFalse(request.pan_sealed_with)
        self.assertEqual(request.pan_file_hash, pdf_pages.sha256(pdf))
        self.assertIn("pan_unsealed", self.actions(request))
        self.assertNotIn("pan_sealed", self.actions(request))
        told = self.env["mail.message"].search(
            [("subject", "=", f"Not sealed: {request.name}")]
        )
        self.assertEqual(told.partner_ids, self.env.user.partner_id)
        self.assertIn(why, told.body)

    def test_an_expired_certificate(self):
        """Valid when the request went out, not any more when it was signed."""
        request = self.send(self.signer_a)
        old = certificate(days=(-20, -1))
        self.company.pan_seal_certificate_id = self.new_certificate(old)
        self.env.flush_all()
        self.sign(request.signer_ids)
        request.invalidate_recordset()
        self.assertNotSealed(request, "expired on")

    def test_a_certificate_of_later(self):
        self.company.pan_seal_certificate_id = self.new_certificate(
            certificate(days=(2, 20))
        )
        self.assertNotSealed(self.signed(), "valid from")

    def test_no_certificate(self):
        self.company.pan_seal_certificate_id = False
        self.assertNotSealed(self.signed(), "No certificate")

    def test_a_certificate_without_its_key(self):
        self.certificate.private_key_id = False
        self.assertNotSealed(self.signed(), "private key")

    def test_a_certificate_that_is_not_for_signing(self):
        self.company.pan_seal_certificate_id = self.new_certificate(
            certificate(sign=False)
        )
        self.assertNotSealed(self.signed(), "not made for signing")

    def test_a_seal_that_fails_halfway(self):
        with (
            patch(f"{SEAL}.pdf_seal.seal", side_effect=ValueError("no")),
            mute_logger(f"{SEAL}.sign_oca_request"),
        ):
            self.assertNotSealed(self.signed(), "could not be made")

    def test_a_key_of_another_certificate(self):
        """The key was replaced: a seal that does not verify is none."""
        self.assertFalse(self.company._pan_seal_problem())
        other = self.new_certificate(certificate())
        key = self.certificate.private_key_id
        key.content = other.private_key_id.content
        self.assertFalse(key.loading_error)
        self.assertIn("not the one", self.company._pan_seal_problem())
        self.assertNotSealed(self.signed(), "not the one of this certificate")
        self.env["mail.message"].search([("subject", "like", "Not sealed")]).unlink()
        with (
            patch.object(
                type(self.company), "_pan_seal_problem", lambda company: False
            ),
            mute_logger(f"{SEAL}.sign_oca_request"),
        ):
            self.assertNotSealed(self.signed(), "could not be made")

    def test_an_elliptic_curve(self):
        pair = certificate(key=ec.generate_private_key(ec.SECP384R1()))
        self.company.pan_seal_certificate_id = self.new_certificate(pair)
        check(self.signed().pan_signed_attachment_id.raw)

    def test_sealed_with_frames(self):
        self.company.pan_signature_frame = True
        pdf = self.signed().pan_signed_attachment_id.raw
        check(pdf)
        self.assertIn(
            "Signed with Sign Pro", PdfReader(BytesIO(pdf)).pages[-2].extract_text()
        )


@tagged("post_install", "-at_install")
class TestSealSettings(SealCase, RightsCase, TransactionCase):
    def test_the_settings_show_what_is_wrong(self):
        settings = self.env["res.config.settings"].create({})
        self.assertFalse(settings.pan_seal_problem)
        self.assertEqual(settings.pan_seal_serial, self.certificate.serial_number)
        self.assertGreater(
            settings.pan_seal_date_end, fields.Datetime.now() + timedelta(days=200)
        )
        self.company.pan_seal_certificate_id = self.new_certificate(
            certificate(days=(-20, -1))
        )
        settings = self.env["res.config.settings"].create({})
        self.assertIn("expired", settings.pan_seal_problem)
        view = self.env.ref("base.res_config_settings_view_form")
        admin = self.admin
        admin.group_ids += self.env.ref("base.group_system")
        arch = settings.with_user(admin).get_view(view.id, "form")["arch"]
        for name in ("pan_seal", "pan_seal_certificate_id", "pan_signature_frame"):
            self.assertIn(f'name="{name}"', arch)

    def test_of_this_company_only(self):
        other = self.env["res.company"].create({"name": "Other"})
        with self.assertRaises(ValidationError):
            other.pan_seal_certificate_id = self.certificate

    def test_who_uses_sign_does_not_touch_the_seal(self):
        company = self.company.with_user(self.admin)
        for values in ({"pan_seal": False}, {"pan_seal_certificate_id": False}):
            with self.assertRaises(AccessError):
                company.write(values)
        with self.assertRaises(AccessError):
            company.read(["pan_seal_certificate_id"])
        with self.assertRaises(AccessError):
            self.request.with_user(self.ann).pan_sealed_with = "Acme Seal (1)"
        with self.assertRaises(AccessError):
            self.request.with_user(self.ann).copy({"pan_sealed_with": "Acme Seal"})

    def test_a_context_does_not_claim_a_seal(self):
        """Only the code that seals may say so. The facts are private to it."""
        self.company.pan_seal = False
        self.sign_all_fields(self.signer.with_user(self.sam))
        last = self.request.signer_ids - self.signer
        self.sign_all_fields(last.sudo().with_context(pan_sealing=True))
        self.assertEqual(self.request.state, "2_signed")
        pdf = self.request.pan_signed_attachment_id.raw or base64.b64decode(
            self.request.pan_signed_pdf
        )
        self.assertNotIn("Digital seal", last_page(pdf))


@tagged("post_install", "-at_install")
class TestSealedParts(SealCase, HttpCase):
    def test_a_part_carries_no_seal_and_says_so(self):
        self.company.pan_seal_visible = True
        annex = self.env["ir.attachment"].create(
            {"name": "Annex.pdf", "raw": sample_pdf(), "mimetype": "application/pdf"}
        )
        request = self.signed(document_ids=[(6, 0, annex.ids)])
        whole = request.pan_signed_attachment_id.raw
        check(whole)
        parts = request.pan_document_ids
        self.assertGreater(len(parts), 1)
        signer = request.signer_ids
        base = f"/pan_sign/signed/{signer.id}/{signer.access_token}"
        # The sealed whole is offered beside them, as it is.
        self.assertEqual(self.url_open(base).content, whole)
        for part in parts:
            pdf = self.url_open(f"{base}/{part.id}").content
            self.assertNotIn(b"/ByteRange", pdf)
            self.assertNotIn("/AcroForm", PdfReader(BytesIO(pdf)).trailer["/Root"])
            page = PdfReader(BytesIO(pdf)).pages[0]
            text = " ".join(page.extract_text().split())
            self.assertIn(f"Copy of pages {part.pages}, without the digital", text)
            self.assertNotIn("Digitally sealed by", text)

    def test_without_a_seal_a_part_is_as_it_is_in_the_whole(self):
        self.company.pan_seal = False
        annex = self.env["ir.attachment"].create(
            {"name": "Annex.pdf", "raw": sample_pdf(), "mimetype": "application/pdf"}
        )
        request = self.signed(document_ids=[(6, 0, annex.ids)])
        _name, pdf = request._pan_download_document(request.pan_document_ids[0])
        page = PdfReader(BytesIO(pdf)).pages[0]
        self.assertNotIn("Copy of pages", page.extract_text())
