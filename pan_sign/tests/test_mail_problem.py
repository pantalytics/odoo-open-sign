import smtplib
from contextlib import contextmanager
from unittest.mock import Mock, patch

from lxml import etree

from odoo.exceptions import AccessError, UserError
from odoo.modules.module import load_script
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools import file_path, mute_logger

from .common import PanSignCase

IrMailServer = "odoo.addons.base.models.ir_mail_server.IrMail_Server"


@contextmanager
def mail_server(refuses=None):
    """One that takes every mail, but not the one to `refuses`. Without this the mails of
    a test stay in the queue."""

    def send_email(server, message, *args, **kwargs):
        if refuses and refuses in message["To"]:
            raise smtplib.SMTPRecipientsRefused({refuses: (550, b"no")})
        return message["Message-Id"]

    with (
        patch(f"{IrMailServer}._disable_send", return_value=False),
        patch(f"{IrMailServer}._connect__", return_value=Mock()),
        patch(f"{IrMailServer}.send_email", send_email),
    ):
        yield


@contextmanager
def no_mail_server():
    """What a server without one gives: nobody answers on port 25."""
    refused = ConnectionRefusedError(111, "Connection refused")
    with patch(f"{IrMailServer}._connect__", side_effect=refused):
        yield


@tagged("post_install", "-at_install")
class TestMailProblem(PanSignCase, TransactionCase):
    def mails(self, request):
        return self.env["mail.mail"].search(
            [("mail_message_id", "in", request.signer_ids.pan_last_mail_id.ids)]
        )

    def invitations(self, partner):
        return self.env["mail.message"].search_count(
            [("partner_ids", "in", partner.ids), ("subject", "like", "Please sign")]
        )

    def test_nobody_was_invited(self):
        with no_mail_server():
            request = self.send(self.signer_a | self.signer_b)
        self.assertEqual(request.state, "0_sent")
        self.env.invalidate_all()  # as read later: OCA puts the newest signer first
        lines = request.pan_mail_problem.split("\n")
        self.assertEqual(len(lines), 2)
        for line, name in zip(lines, ("Ann", "Bob"), strict=True):
            self.assertIn(f"{name} Signer ({name.lower()}@example.com): ", line)
            self.assertIn("Connection failed", line)

    def test_a_mail_that_went_out_says_nothing(self):
        with mail_server():
            request = self.send(self.signer_a)
        sent = request.signer_ids.pan_last_mail_id.notification_ids
        self.assertEqual(sent.notification_status, "sent")
        self.assertFalse(request.pan_mail_problem)

    def test_found_later_by_the_mail_queue(self):
        queued = self.env(context=dict(self.env.context, mail_notify_force_send=False))
        with patch.object(type(self), "env", queued):
            request = self.send(self.signer_a)
        self.assertEqual(self.mails(request).state, "outgoing")
        self.assertFalse(request.pan_mail_problem)
        with no_mail_server():
            self.mails(request).send()
        self.assertIn("Ann Signer", request.pan_mail_problem)
        # Somebody retries the mail itself: it is gone here too.
        self.mails(request).action_retry()
        with mail_server():
            self.mails(request).send()
        self.assertFalse(request.pan_mail_problem)

    @mute_logger("odoo.addons.mail.models.mail_mail")
    def test_only_the_one_that_was_refused(self):
        with mail_server(refuses="bob@example.com"):
            request = self.send(self.signer_a | self.signer_b)
        self.assertNotIn("Ann", request.pan_mail_problem)
        self.assertIn("Bob Signer", request.pan_mail_problem)
        with mail_server():
            request.action_pan_send_again()
        self.assertFalse(request.pan_mail_problem)
        self.assertEqual(self.invitations(self.signer_a), 1, "she had hers")
        self.assertEqual(self.invitations(self.signer_b), 2)

    def test_send_again(self):
        with no_mail_server():
            request = self.send(self.signer_a)
            first = self.mails(request)
            request.action_pan_send_again()
            self.assertTrue(request.pan_mail_problem, "still no mail server")
        with mail_server():
            request.action_pan_send_again()
        self.assertFalse(request.pan_mail_problem)
        self.assertEqual(first.state, "cancel", "a retry does not ask twice")
        self.assertEqual(self.mails(request).recipient_ids, self.signer_a)
        self.assertIn(request.signer_ids.access_url, self.mails(request).body_html)
        self.assertEqual(request.pan_reminder_count, 0, "it is no reminder")
        request.action_pan_send_again()
        self.assertEqual(self.invitations(self.signer_a), 3, "nothing to send")

    def test_a_reminder_that_arrives(self):
        with no_mail_server():
            request = self.send(self.signer_a)
        with mail_server():
            request.action_pan_remind()
        self.assertFalse(request.pan_mail_problem)

    def test_closed_or_signed_says_nothing(self):
        with no_mail_server():
            request = self.send(self.signer_a | self.signer_b)
        request.signer_ids[0].sudo().signed_on = "2026-12-24 10:00:00"
        self.assertNotIn("Ann", request.pan_mail_problem)
        request.cancel()
        self.assertFalse(request.pan_mail_problem)

    def test_not_sent_again_when_it_cannot_be_signed(self):
        with no_mail_server():
            request = self.send(self.signer_a)
        request.pan_valid_until = "2020-01-01"
        with self.assertRaisesRegex(UserError, "in the past"):
            request.action_pan_send_again()

    def test_who_sees_it(self):
        group = "sign_oca.sign_oca_group_user"
        sender = new_test_user(self.env, "problem_sender", group)
        with no_mail_server():
            request = self.send(self.signer_a)
        with self.assertRaises(AccessError):
            request.with_user(sender).action_pan_send_again()
        request.sudo().user_id = sender
        mine = request.with_user(sender)
        self.assertIn("Ann Signer", mine.pan_mail_problem)
        mine.action_pan_send_again()
        self.assertFalse(mine.pan_mail_problem)

    def test_on_the_form(self):
        user = new_test_user(self.env, "form_user", "sign_oca.sign_oca_group_user")
        views = (
            self.env["sign.oca.request"]
            .with_user(user)
            .get_views([(False, "form"), (False, "kanban")])["views"]
        )
        form = etree.fromstring(views["form"]["arch"])
        self.assertTrue(form.xpath("//button[@name='action_pan_send_again']"))
        for view in views.values():
            arch = etree.fromstring(view["arch"])
            self.assertTrue(arch.xpath("//*[@invisible='not pan_mail_problem']"))

    def test_an_open_request_from_before(self):
        with no_mail_server():
            request = self.send(self.signer_a | self.signer_b)
        kept = request.signer_ids.mapped("pan_last_mail_id")
        self.assertEqual(len(kept), 2)
        request.signer_ids.sudo().pan_last_mail_id = False
        self.env.flush_all()
        path = file_path("pan_sign/migrations/19.0.1.6.1/post-migrate.py")
        load_script(path, "pan_last_mail").migrate(self.env.cr, "19.0.1.6.0")
        self.env.invalidate_all()
        self.assertEqual(request.signer_ids.mapped("pan_last_mail_id"), kept)
        self.assertIn("Ann Signer", request.pan_mail_problem)


@tagged("post_install", "-at_install")
class TestIdentified(PanSignCase, TransactionCase):
    """What the audit trail says about how we know who signed."""

    def identified(self, signer):
        """As it is for somebody who is not logged in as the signer."""
        signer = signer.with_user(self.env.ref("base.public_user")).sudo()
        logs = self.env["sign.oca.request.log"].sudo()
        return signer._pan_identified(
            logs.search([("request_id", "=", signer.request_id.id)])
        )

    def test_a_mail_that_went_out(self):
        with mail_server():
            request = self.send(self.signer_a)
        self.assertIn("sent to the signer's email", self.identified(request.signer_ids))

    @mute_logger("odoo.addons.mail.models.mail_mail")
    def test_a_mail_that_did_not(self):
        with no_mail_server():
            request = self.send(self.signer_a)
        words = self.identified(request.signer_ids)
        self.assertNotIn("sent to", words)
        self.assertIn("does not know of a mail", words)
        with mail_server():
            request.action_pan_send_again()
        self.assertIn("sent to the signer's email", self.identified(request.signer_ids))
        # The first one is still what it was.
        with no_mail_server():
            request.action_pan_remind()
        self.assertIn("sent to the signer's email", self.identified(request.signer_ids))

    @mute_logger("odoo.addons.mail.models.mail_mail")
    def test_a_new_link_that_was_not_mailed(self):
        """That the link before it arrived says nothing about this one."""
        with mail_server():
            request = self.send(self.signer_a)
            request.action_pan_remind()
        signer = request.signer_ids
        self.assertTrue(signer.pan_mailed)
        token = signer.access_token
        self.signer_a.email = "ann.new@example.com"
        with no_mail_server():
            request.action_pan_remind()
        self.assertNotEqual(signer.access_token, token)
        self.assertFalse(signer.pan_mailed)
        self.assertNotIn("sent to", self.identified(signer))
        self.assertTrue(request.pan_mail_problem)
        with mail_server():
            request.action_pan_send_again()
        self.assertIn("sent to the signer's email", self.identified(signer))

    def test_a_colleague_who_reads_in_odoo(self):
        """Nothing was mailed: whoever used their link had it from their inbox."""
        colleague = new_test_user(
            self.env, "inbox", "base.group_user", notification_type="inbox"
        )
        colleague.partner_id.email = "inbox@example.com"
        with mail_server():
            request = self.send(colleague.partner_id)
        self.assertNotIn("sent to", self.identified(request.signer_ids))
        with self.assertRaises(AccessError):
            request.signer_ids.with_user(colleague).pan_mailed = True
