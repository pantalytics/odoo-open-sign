import base64

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged

from .common import TemplateCase


@tagged("post_install", "-at_install")
class TestSendAlong(TemplateCase, TransactionCase):
    """Copies, attachments and the terms of the company."""

    def file(self, user=None, **values):
        files = self.env["ir.attachment"].with_user(user or self.ann)
        return files.create(
            dict({"name": "House rules.txt", "raw": b"No smoking"}, **values)
        )

    def test_a_copy_for_who_does_not_sign(self):
        reader = self.env["res.partner"].create(
            {"name": "Cara Copy", "email": "cara@example.com"}
        )
        request = self.draft(pan_cc_ids=[(6, 0, (reader | self.signer_a).ids)])
        request.action_send()
        self.assertFalse(self.mails_to(reader))
        self.sign_all(request.signer_ids)
        mail = self.mails_to(reader)
        self.assertEqual(len(mail), 1)
        self.assertIn("Cara Copy", mail.body)
        self.assertEqual(
            mail.attachment_ids.checksum, request.pan_signed_attachment_id.checksum
        )
        log = self.logs(request).filtered(lambda line: line.action == "pan_copy")
        self.assertEqual(log.mapped("pan_note"), ["Cara Copy <cara@example.com>"])
        # The signer who is in copy as well gets one mail, not two.
        self.assertEqual(len(self.mails_to(self.signer_a)), 2)

    def test_a_copy_that_goes_nowhere_is_told(self):
        reader = self.env["res.partner"].create({"name": "No Address"})
        with self.assertRaises(UserError):
            self.draft(pan_cc_ids=[(4, reader.id)]).action_send()

    def test_attachments_go_with_the_invitation(self):
        file = self.file()
        request = self.draft(pan_attachment_ids=[(4, file.id)])
        request.action_send()
        sent = self.mails_to(self.signer_a).attachment_ids
        self.assertEqual(sent.raw, b"No smoking")
        log = self.logs(request).filtered(lambda x: x.action == "pan_attachment")
        self.assertIn("House rules.txt, SHA-256 ", log.pan_note)
        request.action_pan_remind()
        self.assertFalse(self.mails_to(self.signer_a)[-1:].attachment_ids)
        # The request keeps its own copy, whatever happens to the file it came from.
        self.assertNotEqual(request.pan_attachment_ids, file)
        file.raw = b"Changed"
        self.assertEqual(request.pan_attachment_ids.raw, b"No smoking")
        with self.assertRaises(UserError):
            request.pan_attachment_ids.raw = b"Changed"
        with self.assertRaises(UserError):
            request.pan_attachment_ids = False

    def test_only_a_file_the_sender_may_read(self):
        secret = self.file(self.bob, name="secret.txt", raw=b"Bob only")
        with self.assertRaises(AccessError):
            self.draft(pan_attachment_ids=[(4, secret.id)])
        request = self.draft()
        with self.assertRaises(AccessError):
            request.pan_attachment_ids = [(4, secret.id)]
        window = self.env["pan.sign.send"].with_user(self.ann)
        with self.assertRaises(AccessError):
            window.with_context(pan_sign_no_record=True).create(
                {
                    "name": "X",
                    "upload": base64.b64encode(self.pdf),
                    "signer_ids": [(0, 0, {"partner_id": self.signer_a.id})],
                    "document_ids": [(4, secret.id)],
                }
            )

    def test_terms_are_off_until_somebody_turns_them_on(self):
        company = self.env.company
        company.pan_sign_terms_text = "Our <b>terms</b> apply."
        self.draft().action_send()
        self.assertNotIn("terms", self.mails_to(self.signer_a).body)
        company.write(
            {"pan_sign_terms": True, "pan_sign_terms_url": "https://example.com/t"}
        )
        self.draft(self.signer_b).action_send()
        body = self.mails_to(self.signer_b).body
        self.assertIn("Our &lt;b&gt;terms&lt;/b&gt; apply.", body)
        self.assertIn('href="https://example.com/t"', body)

    def test_links_are_https(self):
        for url in ("http://example.com", "javascript:alert(1)", "https://", "/web"):
            with self.subTest(url=url):
                with self.assertRaises(ValidationError):
                    self.env.company.pan_sign_terms_url = url
                with self.assertRaises(ValidationError):
                    self.template.pan_redirect_url = url
        self.template.pan_redirect_url = "https://example.com/thanks?a=1"
        self.assertEqual(self.draft().pan_redirect_url, self.template.pan_redirect_url)
