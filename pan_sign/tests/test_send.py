import base64
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..models import pdf_pages
from .common import PanSignCase


@tagged("post_install", "-at_install")
class TestSend(PanSignCase, TransactionCase):
    def test_request_created_from_record(self):
        request = self.send(self.signer_a)
        self.assertTrue(request.pan_managed)
        self.assertEqual(request.record_ref, self.record)
        self.assertEqual(request.state, "0_sent")
        self.assertEqual(request.signer_ids.partner_id, self.signer_a)
        self.assertEqual(
            request.signer_ids.role_id, self.env.ref("pan_sign.sign_role_signer_1")
        )
        # The signature page comes after the document, and the fields sit on it.
        pages = pdf_pages.page_count(self.pdf)
        sent = request.data and pdf_pages.page_count(base64.b64decode(request.data))
        self.assertEqual(sent, pages + 1)
        items = list(request.signatory_data.values())
        self.assertEqual(len(items), 3)
        self.assertEqual({i["page"] for i in items}, {pages + 1})
        self.assertEqual(
            {i["field_id"] for i in items},
            {
                self.env.ref("sign_oca.sign_field_signature").id,
                self.env.ref("sign_oca.sign_field_name").id,
                self.env.ref("pan_sign.sign_field_date").id,
            },
        )
        self.assertTrue(request.pan_original_hash)

    def test_invitation_mail_threads_on_the_record(self):
        request = self.send(self.signer_a)
        invite = self.env["mail.message"].search(
            [
                ("model", "=", "res.partner"),
                ("res_id", "=", self.record.id),
                ("partner_ids", "in", self.signer_a.ids),
            ]
        )
        self.assertEqual(len(invite), 1)
        self.assertIn("Please sign", invite.subject)
        self.assertIn(request.signer_ids.access_url, invite.body)
        self.assertIn("Please sign before Friday.", invite.body)
        self.assertEqual(invite.author_id, self.env.user.partner_id)
        mail = self.env["mail.mail"].search([("mail_message_id", "=", invite.id)])
        self.assertEqual(mail.recipient_ids, self.signer_a)
        # A note on the record says who it went to; the link is not in it.
        note = self.record.message_ids.filtered(
            lambda m: "for signature to" in (m.body or "")
        )
        self.assertEqual(len(note), 1)
        self.assertNotIn(request.signer_ids.access_token, note.body)

    def test_last_page_placement_adds_no_page(self):
        request = self.send(self.signer_a | self.signer_b, placement="last_page")
        pages = pdf_pages.page_count(self.pdf)
        self.assertEqual(pdf_pages.page_count(base64.b64decode(request.data)), pages)
        roles = {i["role_id"] for i in request.signatory_data.values()}
        self.assertEqual(len(roles), 2)

    def test_signer_needs_an_email(self):
        nobody = self.env["res.partner"].create({"name": "No Mail"})
        with self.assertRaises(UserError):
            self.send(nobody)

    def test_reminders(self):
        request = self.send(self.signer_a)
        Request = self.env["sign.oca.request"]
        Request._cron_pan_sign_reminders()
        self.assertEqual(request.pan_reminder_count, 0, "not due yet")
        request.pan_last_sent = fields.Datetime.now() - timedelta(days=4)
        Request._cron_pan_sign_reminders()
        self.assertEqual(request.pan_reminder_count, 1)
        reminder = self.env["mail.message"].search(
            [
                ("model", "=", "res.partner"),
                ("res_id", "=", self.record.id),
                ("subject", "like", "Reminder"),
            ]
        )
        self.assertEqual(reminder.partner_ids, self.signer_a)
        Request._cron_pan_sign_reminders()
        self.assertEqual(
            request.pan_reminder_count, 1, "the next one waits another interval"
        )
        request.write(
            {
                "pan_last_sent": fields.Datetime.now() - timedelta(days=30),
                "pan_reminder_max": 1,
            }
        )
        Request._cron_pan_sign_reminders()
        self.assertEqual(request.pan_reminder_count, 1, "stops at the maximum")
        self.assertIn(
            "pan_reminder",
            request.env["sign.oca.request.log"]
            .search([("request_id", "=", request.id)])
            .mapped("action"),
        )
