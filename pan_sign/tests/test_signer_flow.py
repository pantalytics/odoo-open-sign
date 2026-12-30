import base64
from io import BytesIO

from odoo.tests import HttpCase, tagged
from odoo.tools import mute_logger
from odoo.tools.pdf import PdfReader

from ..models import pdf_pages
from .common import SignerCase


@tagged("post_install", "-at_install")
class TestSignerFlow(SignerCase, HttpCase):
    def test_signer_flow_attaches_signed_pdf_with_audit_trail(self):
        request = self.send(self.signer_a)
        signer = request.signer_ids
        self.env.flush_all()

        # The link from the mail opens the signing page, without logging in.
        page = self.url_open(signer.access_url)
        self.assertEqual(page.status_code, 200)
        content = self.url_open(f"/sign_oca/content/{signer.id}/{signer.access_token}")
        self.assertEqual(content.headers["Content-Type"], "application/pdf")

        info = self.sign(signer, overrides={"signature": {"position_x": 90, "page": 1}})
        self.assertEqual(info["pan_sign"]["document"], request.name)
        self.assertEqual(info["pan_sign"]["signer"], "Ann Signer")
        self.assertTrue(info["partner"]["pan_date"])

        request.invalidate_recordset()
        signer.invalidate_recordset()
        self.assertEqual(request.state, "2_signed")
        self.assertTrue(signer.signed_on)

        # Only the values came from the browser: the date is the server's, the
        # signature stayed where it was placed.
        items = {
            i["field_type"] + str(i["field_id"]): i
            for i in request.signatory_data.values()
        }
        date_item = items["text" + str(self.env.ref("pan_sign.sign_field_date").id)]
        self.assertEqual(date_item["value"], info["partner"]["pan_date"])
        sig_item = items[
            "signature" + str(self.env.ref("sign_oca.sign_field_signature").id)
        ]
        self.assertEqual(sig_item["position_x"], 10)
        self.assertNotEqual(sig_item["page"], 1)

        # The signed PDF, audit trail last, is on the record and in its chatter.
        attachment = request.pan_signed_attachment_id
        self.assertEqual(
            (attachment.res_model, attachment.res_id), ("res.partner", self.record.id)
        )
        self.assertIn("(signed)", attachment.name)
        signed = base64.b64decode(request.data)
        self.assertEqual(
            pdf_pages.page_count(attachment.raw), pdf_pages.page_count(signed) + 1
        )
        self.assertEqual(request.pan_signed_hash, pdf_pages.sha256(signed))
        audit = PdfReader(BytesIO(attachment.raw)).pages[-1].extract_text()
        self.assertIn("Audit trail", audit)
        self.assertIn(request.pan_original_hash, audit)
        self.assertIn("eIDAS", audit)
        self.assertIn("PanSignTest/1.0", audit)
        posted = self.record.message_ids.filtered(
            lambda m: attachment in m.attachment_ids
        )
        self.assertTrue(posted)

        # The audit log has the signer's IP and browser.
        sign_log = self.env["sign.oca.request.log"].search(
            [("request_id", "=", request.id), ("action", "=", "sign")]
        )
        self.assertEqual(sign_log.pan_user_agent, "PanSignTest/1.0")
        self.assertTrue(sign_log.ip)
        self.assertIn(
            "pan_completed",
            self.env["sign.oca.request.log"]
            .search([("request_id", "=", request.id)])
            .mapped("action"),
        )

        # The signer gets the copy, and their link now offers the download.
        copy = self.env["mail.message"].search(
            [
                ("model", "=", "res.partner"),
                ("res_id", "=", self.record.id),
                ("subject", "like", "Signed:"),
            ]
        )
        self.assertEqual(copy.partner_ids, self.signer_a)
        self.assertEqual(copy.attachment_ids, attachment)
        done = self.url_open(signer.access_url)
        self.assertIn(f"/pan_sign/signed/{signer.id}/", done.text)
        download = self.url_open(f"/pan_sign/signed/{signer.id}/{signer.access_token}")
        self.assertEqual(download.content, attachment.raw)
        self.assertEqual(
            self.url_open(f"/pan_sign/signed/{signer.id}/wrong-token").status_code, 404
        )

    def test_two_signers_complete_only_after_both(self):
        request = self.send(self.signer_a | self.signer_b)
        self.env.flush_all()
        first, second = request.signer_ids.sorted(lambda s: s.role_id.name)
        self.sign(first)
        request.invalidate_recordset()
        self.assertEqual(request.state, "0_sent")
        self.assertFalse(request.pan_signed_attachment_id)
        self.sign(second)
        request.invalidate_recordset()
        self.assertEqual(request.state, "2_signed")
        self.assertTrue(request.pan_signed_attachment_id)
        self.assertEqual(len(request.signer_ids.filtered("signed_on")), 2)

    def test_what_the_signer_types_is_text(self):
        """Markup in a name is printed as it was typed, and names keep their letters."""
        request = self.send(self.signer_a)
        self.env.flush_all()
        typed = 'Łucja & Zoon <b>BV</b> <img src="file:///etc/hostname"/>'
        self.sign(request.signer_ids, overrides={"text": {"value": typed}})
        request.invalidate_recordset()
        self.assertEqual(request.state, "2_signed")
        page = PdfReader(BytesIO(base64.b64decode(request.data))).pages[-1]
        text = " ".join(page.extract_text().split())
        self.assertIn("Łucja & Zoon <b>BV</b>", text)
        self.assertIn("<img", text)

    def test_a_signature_that_is_no_image_does_not_sign(self):
        request = self.send(self.signer_a)
        signer = request.signer_ids
        self.env.flush_all()
        with mute_logger("odoo.http"), self.assertRaises(AssertionError):
            self.sign(
                signer,
                overrides={"signature": {"value": "data:image/png;base64,AAAA"}},
            )
        signer.invalidate_recordset()
        self.assertFalse(signer.signed_on)
        self.sign(signer)
        signer.invalidate_recordset()
        self.assertTrue(signer.signed_on)

    def test_a_signer_whose_name_cannot_be_printed(self):
        """Told on the page and in our own pages; signing goes on with a typed name."""
        self.signer_a.name = "王伟"
        request = self.send(self.signer_a)
        signer = request.signer_ids
        self.env.flush_all()
        page = PdfReader(BytesIO(base64.b64decode(request.data))).pages[-1]
        self.assertIn("ann@example.com", page.extract_text())
        info = self.sign(signer, overrides={"text": {"value": "Wang Wei"}})
        self.assertEqual(info["pan_sign"]["unprintable"], ["name"])
        self.assertEqual(info["pan_sign"]["signer"], "王伟")
        request.invalidate_recordset()
        self.assertEqual(request.state, "2_signed")
        audit = PdfReader(BytesIO(request.pan_signed_attachment_id.raw)).pages[-1]
        text = "".join(audit.extract_text().split())
        self.assertIn("[U+738B][U+4F1F]", text)

    def test_a_link_that_was_replaced_while_the_page_was_open(self):
        request = self.send(self.signer_a)
        signer = request.signer_ids
        old = signer.access_token
        self.signer_a.email = "new@example.com"
        request.action_pan_remind()
        self.env.flush_all()
        with (
            mute_logger("odoo.http"),
            self.assertRaisesRegex(AssertionError, "This link does not work any more"),
        ):
            self.rpc(f"/sign_oca/sign/{signer.id}/{old}", items={})
        signer.invalidate_recordset()
        self.assertFalse(signer.signed_on)

    def test_the_sender_hears_that_it_is_signed(self):
        request = self.send(self.signer_a)
        self.env.flush_all()
        self.sign(request.signer_ids)
        told = self.env["mail.message"].search(
            [("subject", "=like", "Signed by everyone%")]
        )
        self.assertEqual(told.partner_ids, self.env.user.partner_id)
        self.assertEqual(told.attachment_ids, request.pan_signed_attachment_id)

    def test_the_signed_copy_stays_with_the_request(self):
        """The file on the record is a copy: changing it changes nothing here."""
        request = self.send(self.signer_a)
        signer = request.signer_ids
        self.env.flush_all()
        self.sign(signer)
        request.invalidate_recordset()
        content = request.pan_signed_attachment_id.raw
        self.assertEqual(request.pan_file_hash, pdf_pages.sha256(content))
        request.pan_signed_attachment_id.unlink()
        self.env.flush_all()
        download = self.url_open(f"/pan_sign/signed/{signer.id}/{signer.access_token}")
        self.assertEqual(download.content, content)
