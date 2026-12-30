import base64
from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger
from odoo.tools.pdf import PdfReader, PdfWriter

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
        self.assertIn("Please sign before Friday.", invite.body)
        self.assertEqual(invite.author_id, self.env.user.partner_id)
        mail = self.env["mail.mail"].search([("mail_message_id", "=", invite.id)])
        self.assertEqual(mail.recipient_ids, self.signer_a)
        # The mail has the signing link; what Odoo keeps for the sender has not.
        signer = request.signer_ids
        self.assertIn(signer.access_url, mail.body_html)
        self.assertNotIn(signer.access_token, invite.body)
        self.assertIn(f"/pan_sign/open/{signer.id}", invite.body)
        self.assertEqual(signer.pan_email, "ann@example.com")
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

    def test_one_failing_request_does_not_stop_the_reminders(self):
        first = self.send(self.signer_a)
        second = self.send(self.signer_b)
        (first | second).pan_last_sent = fields.Datetime.now() - timedelta(days=4)
        Request = type(self.env["sign.oca.request"])
        remind = Request._pan_remind

        def fail_on_first(request):
            if request == first:
                raise ValueError("broken")
            return remind(request)

        with (
            patch.object(Request, "_pan_remind", fail_on_first),
            mute_logger("odoo.addons.pan_sign.models.sign_oca_request"),
        ):
            self.env["sign.oca.request"]._cron_pan_sign_reminders()
        self.assertEqual(first.pan_reminder_count, 0)
        self.assertEqual(second.pan_reminder_count, 1)

    def test_a_cron_that_is_killed_half_way_mails_nobody_twice(self):
        """All that it did is undone, mails that still have to go out included."""
        requests = self.send(self.signer_a) | self.send(self.signer_b)
        requests.pan_last_sent = fields.Datetime.now() - timedelta(days=4)
        requests.flush_recordset()
        Request = type(self.env["sign.oca.request"])
        remind = Request._pan_remind
        reminders = [("subject", "like", "Reminder")]
        done = []

        class Killed(BaseException):
            pass

        def killed_on_second(request):
            if done:
                raise Killed
            done.append(request)
            return remind(request)

        with (
            patch.object(Request, "_pan_remind", killed_on_second),
            self.assertRaises(Killed),
            self.env.cr.savepoint(),
        ):
            requests._cron_pan_sign_reminders()
        self.env.invalidate_all()
        self.assertEqual(requests.mapped("pan_reminder_count"), [0, 0])
        self.assertFalse(self.env["mail.message"].search_count(reminders))
        requests._cron_pan_sign_reminders()
        self.assertEqual(requests.mapped("pan_reminder_count"), [1, 1])
        self.assertEqual(self.env["mail.message"].search_count(reminders), 2)

    def test_only_a_readable_pdf_is_sent(self):
        def upload(content):
            return self.send(
                self.signer_a, source="upload", upload=base64.b64encode(content)
            )

        with self.assertRaisesRegex(UserError, "not a PDF"):
            upload(b"PK a zip")
        with self.assertRaisesRegex(UserError, "damaged or has a password"):
            upload(b"%PDF-1.4 cut off")
        writer = PdfWriter()
        writer.add_page(PdfReader(BytesIO(self.pdf)).pages[0])
        writer.encrypt("secret")
        locked = BytesIO()
        writer.write(locked)
        with self.assertRaisesRegex(UserError, "damaged or has a password"):
            upload(locked.getvalue())

    def test_the_company_is_that_of_the_record(self):
        other = self.env["res.company"].create({"name": "Second Company"})
        self.record.company_id = other
        self.assertEqual(self.send(self.signer_a).company_id, other)

    def test_a_draft_that_cannot_be_signed_is_not_sent(self):
        request = self.send(self.signer_a | self.signer_b, placement="manual")
        field = self.env.ref("sign_oca.sign_field_signature")
        roles = request.signer_ids.sorted("id").role_id
        request.add_item({"field_id": field.id, "role_id": roles[0].id})
        with self.assertRaisesRegex(ValidationError, "Place a field for"):
            request.action_send()
        request.signer_ids.role_id = roles[0]
        with self.assertRaisesRegex(ValidationError, "role of their own"):
            request.action_send()
        request.signer_ids[1:].unlink()
        request.pan_valid_until = "2020-01-01"
        with self.assertRaisesRegex(ValidationError, "in the past"):
            request.action_send()
        request.pan_valid_until = False
        # The hash is of the document that goes out, also when it was replaced.
        request.data = base64.b64encode(self.pdf + b"\n")
        request.action_send()
        self.assertEqual(request.state, "0_sent")
        self.assertEqual(request.pan_original_hash, pdf_pages.sha256(self.pdf + b"\n"))
