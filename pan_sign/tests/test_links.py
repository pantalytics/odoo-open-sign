import base64
import email
import time
from email.message import EmailMessage
from email.policy import SMTP
from io import BytesIO
from urllib.parse import quote

from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools.pdf import PdfReader

from ..hooks import post_init_hook
from ..models import signing_links
from .common import PanSignCase


@tagged("post_install", "-at_install")
class TestLinks(PanSignCase, TransactionCase):
    """A signing link stays in the mail to its signer."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.request = cls.send(cls.signer_a)
        cls.signer = cls.request.signer_ids
        cls.token = cls.signer.access_token
        cls.url = f"https://odoo.example.com{cls.signer.access_url}"
        cls.invite = cls.env["mail.message"].search(
            [("partner_ids", "in", cls.signer_a.ids)], limit=1, order="id desc"
        )

    def reply(self, text, html, attach=None):
        mail = EmailMessage(policy=SMTP)
        mail["From"] = "Ann Signer <ann@example.com>"
        mail["To"] = "catchall@example.com"
        mail["Subject"] = "Re: Please sign"
        mail["Message-Id"] = f"<reply-{len(text)}-{len(html)}@example.com>"
        mail["In-Reply-To"] = self.invite.message_id
        mail.set_content(text)
        mail.add_alternative(html, subtype="html")
        for content, kind in attach or []:
            if isinstance(content, EmailMessage):
                mail.add_attachment(content)
            else:
                mail.add_attachment(
                    content.encode(),
                    maintype="text",
                    subtype=kind,
                    filename=f"a.{kind}",
                )
        return mail

    def receive(self, mail, save_original=True):
        self.env["mail.thread"].message_process(
            False, mail.as_bytes(), save_original=save_original
        )
        message = self.env["mail.message"].search(
            [("message_id", "=", mail["Message-Id"])]
        )
        self.assertEqual(
            (message.model, message.res_id), ("res.partner", self.record.id)
        )
        return message

    def assert_no_link(self, message):
        self.assertNotIn(self.token, message.body)
        for file in message.attachment_ids:
            raw = file.raw
            self.assertNotIn(self.token.encode(), raw, file.name)
            self.assertNotIn(self.token[:18].encode(), raw, file.name)

    def test_a_reply_keeps_its_text_and_not_the_link(self):
        html = f'<p>I have a question</p><blockquote><a href="{self.url}">Sign</a></blockquote>'
        forwarded = EmailMessage(policy=SMTP)
        forwarded["Subject"] = "Please sign"
        forwarded.set_content(html, subtype="html", cte="base64")
        mail = self.reply(
            f"I have a question\n> {self.url}\n",
            html,
            [(html, "html"), (f"see {self.url}", "plain"), (forwarded, None)],
        )
        message = self.receive(mail)
        self.assertIn("I have a question", message.body)
        self.assertIn(f"/pan_sign/open/{self.signer.id}", message.body)
        self.assertGreaterEqual(len(message.attachment_ids), 4)
        self.assert_no_link(message)
        for file in message.attachment_ids.filtered(lambda f: f.name.endswith(".eml")):
            mail = email.message_from_bytes(file.raw)
            decoded = "".join(
                part.get_payload(decode=True).decode()
                for part in mail.walk()
                if not part.is_multipart()
            )
            self.assertIn("I have a question", decoded)
            self.assertNotIn(self.token, decoded)

    def test_a_link_rewritten_by_a_mail_program(self):
        broken = self.url.replace(
            self.token, self.token[:24] + "\n> " + self.token[24:]
        )
        wrapped = f"https://safe.example.net/?url={quote(self.url, safe='')}&data=1"
        coded = (
            "https://safe.example.net/v2/url?u=https-3A__odoo.example.com_{}_{}".format(
                self.signer.id, self.token.replace("-", "-2D")
            )
        )
        for text in (broken, wrapped, coded, self.url.upper()):
            with self.subTest(text=text):
                html = f"<p>{text}</p>"
                message = self.receive(self.reply(text, html), save_original=False)
                digits = "".join(c for c in message.body.lower() if c.isalnum())
                self.assertNotIn(self.token[-12:], digits)

    def test_a_file_made_to_be_slow(self):
        """The time grows with the size only. These take a fraction of a second each;
        without a maximum on the repeats the first one takes more than half a minute."""
        tag, wide = "<aaaaaaaa>", "<" + "x" * 290 + "aaaaaaaa>"
        for name, piece in {
            "tags": tag,
            "tags and hyphens": tag * 30 + "-" + tag * 30 + "aaaa",
            "wide tags": wide * 20 + "-" + wide * 20 + "aaaa",
            "open tags": "aaaaaaaa<" + "x" * 299,
            "spaces": "aaaaaaaa" + " " * 5000,
            "coded hyphens": "aaaaaaaa%" + "25" * 5000,
            "one word": "a",
        }.items():
            with self.subTest(name):
                text = (piece * (200_000 // len(piece) + 1))[:200_000]
                start = time.monotonic()
                signing_links.clean_file(self.env, "a.txt", text)
                self.assertLess(time.monotonic() - start, 10)

    def test_a_link_in_a_very_large_file(self):
        """Above the maximum a link is still found, in all its spellings, as long as it
        is not broken off over lines."""
        filler = "a line of a log\n" * (signing_links.MAX_BROKEN // 16 + 1)
        broken = self.url.replace(
            self.token, self.token[:24] + "\n> " + self.token[24:]
        )
        for text in (
            self.url,
            quote(self.url, safe=""),
            self.token.replace("-", "-2D"),
        ):
            clean = signing_links.without_links(self.env, filler + text)
            self.assertNotIn(self.token[-12:], clean)
        self.assertNotIn(
            self.token[-12:], signing_links.without_links(self.env, broken)
        )
        self.assertIn(
            self.token[-12:], signing_links.without_links(self.env, filler + broken)
        )

    def test_mails_in_mails(self):
        """A mail attached to a mail is opened, a few deep: each one is read again."""
        mail = self.reply(f"see {self.url}", f"<p>{self.url}</p>")
        for number in range(signing_links.MAX_NESTED - 1):
            outer = EmailMessage(policy=SMTP)
            outer.set_content(f"level {number}")
            outer.add_attachment(
                mail.as_bytes(),
                maintype="application",
                subtype="octet-stream",
                filename="mail.eml",
            )
            mail = outer
        content = signing_links.clean_file(self.env, "mail.eml", mail.as_bytes())
        for _number in range(signing_links.MAX_NESTED - 1):
            content = list(email.message_from_bytes(content).walk())[-1].get_payload(
                decode=True
            )
        parts = [
            p.get_payload(decode=True) or b""
            for p in email.message_from_bytes(content).walk()
        ]
        self.assertIn(b"see ", b"".join(parts))
        self.assertNotIn(self.token.encode(), b"".join(parts))

    def test_a_mail_with_too_many_parts_in_one_another(self):
        parts = "".join(
            f"Content-Type: multipart/mixed; boundary={n}\n\n--{n}\n"
            for n in range(10000, 11500)
        )
        clean = signing_links.clean_file(self.env, "a.eml", f"{self.url}\n{parts}")
        self.assertNotIn(self.token.encode(), clean)

    def test_other_ways_into_a_chatter(self):
        note = self.record.message_post(body=f"see {self.url}")
        self.assertNotIn(self.token, note.body)
        note.body = f"see {self.url}"
        self.assertNotIn(self.token, note.body)
        other = "https://example.com/6b1f3a52-0000-4000-8000-123456789abc"
        self.assertIn(other, self.record.message_post(body=other).body)

    def test_a_record_made_from_a_mail(self):
        mail = self.reply(self.url, f"<p>{self.url}</p>")
        parsed = self.env["mail.thread"].message_parse(mail)
        self.assertNotIn(self.token, parsed["body"])

    def test_a_reminder_to_another_address(self):
        """The link of the first address stops, and the log has both addresses."""
        ann = new_test_user(self.env, "links_ann", "sign_oca.sign_oca_group_user")
        self.request.user_id = ann
        self.request.with_user(ann).action_pan_remind()
        self.assertEqual(
            self.signer.access_token, self.token, "same address, same link"
        )
        self.signer_a.email = "other@example.com"
        self.request.with_user(ann).action_pan_remind()
        self.signer_a.email = "ann@example.com"
        self.assertNotEqual(self.signer.access_token, self.token)
        self.assertEqual(self.signer.pan_email, "other@example.com")
        log = self.env["sign.oca.request.log"].search(
            [("request_id", "=", self.request.id), ("pan_note", "!=", False)]
        )
        self.assertEqual(
            log.mapped("pan_note"),
            ["ann@example.com", "ann@example.com", "other@example.com"],
        )
        self.assertEqual(log[-1]._pan_who(), ann.name)
        audit = PdfReader(BytesIO(self.request._pan_audit_trail_pdf()))
        text = " ".join(audit.pages[0].extract_text().split())
        self.assertIn("other@example.com", text)

    def test_a_reminder_to_one_more_address(self):
        self.signer_a.email = "ann@example.com, other@example.com"
        self.request.action_pan_remind()
        self.assertNotEqual(self.signer.access_token, self.token)

    def test_what_was_there_before_the_install(self):
        """Requests from before go on as they were, and lose the links in messages."""
        draft = self.request.copy()
        self.env.cr.execute(
            "UPDATE sign_oca_request SET pan_last_sent = NULL WHERE id = %s",
            (self.request.id,),
        )
        note = self.record.message_post(body="old")
        self.env.cr.execute(
            "UPDATE mail_message SET body = %s WHERE id = %s",
            (f'<p>Before <a href="{self.url}">Sign</a></p>', note.id),
        )
        self.env.invalidate_all()
        post_init_hook(self.env)
        self.env.invalidate_all()
        self.assertIn("Before", note.body)
        self.assertNotIn(self.token, note.body)
        self.assertEqual(self.signer.access_token, self.token, "the mailed link works")
        self.assertEqual(
            (self.request.pan_reminder_days, draft.pan_reminder_days), (0, 3)
        )
        mails = self.env["mail.mail"].search_count([])
        self.env["sign.oca.request"]._cron_pan_sign_reminders()
        self.assertEqual(self.env["mail.mail"].search_count([]), mails)
        self.assertEqual(base64.b64decode(self.request.data)[:5], b"%PDF-")
        # Nobody wrote down which address the link went to, so a reminder has a new one.
        self.signer.pan_email = False
        self.request.action_pan_remind()
        self.assertNotEqual(self.signer.access_token, self.token)
