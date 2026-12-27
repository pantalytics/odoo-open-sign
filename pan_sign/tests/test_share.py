import base64
import re
from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from odoo import fields
from odoo.addons.base.models.ir_http import IrHttp
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools.pdf import PdfReader

from ..models.pan_sign_share import MAILS_PER_ADDRESS_A_DAY, MAILS_PER_IP_AN_HOUR
from .common import SignerCase
from .test_rights import MANAGER, USER


class ShareCase(SignerCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ann = new_test_user(cls.env, "share_ann", USER, email="ann.us@example.com")
        cls.bob = new_test_user(cls.env, "share_bob", USER)
        cls.boss = new_test_user(cls.env, "share_boss", MANAGER)
        cls.role = cls.env.ref("pan_sign.sign_role_signer_1")
        cls.template = (
            cls.env["sign.oca.template"]
            .with_user(cls.ann)
            .create({"name": "House rules", "data": base64.b64encode(cls.pdf)})
        )
        cls.add_field(cls.role)
        cls.share = (
            cls.env["pan.sign.share"]
            .with_user(cls.ann)
            .create({"template_id": cls.template.id})
        )

    @classmethod
    def add_field(cls, role):
        return cls.env["sign.oca.template.item"].create(
            {
                "template_id": cls.template.id,
                "field_id": cls.env.ref("sign_oca.sign_field_signature").id,
                "role_id": role.id,
                "position_x": 10,
                "position_y": 70,
                "width": 20,
                "height": 5,
                "required": True,
            }
        )

    def requests(self):
        return self.env["sign.oca.request"].search(
            [("pan_share_id", "=", self.share.id)], order="id"
        )

    def mails(self, address):
        return self.env["mail.message"].search(
            [("partner_ids.email_normalized", "=", address)], order="id"
        )


@tagged("post_install", "-at_install")
class TestSharePage(ShareCase, HttpCase):
    def setUp(self):
        super().setUp()
        self.path = self.share.url[len(self.share.get_base_url()) :]
        self.env.flush_all()

    def ask(self, name="Vera Visitor", email="vera@example.com", **kwargs):
        page = self.url_open(self.path)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
        answer = self.url_open(
            self.path,
            data={
                "name": name,
                "email": email,
                "csrf_token": token and token[1],
                **kwargs,
            },
        )
        self.env.invalidate_all()
        return answer

    def test_from_the_link_to_a_signed_copy(self):
        page = self.url_open(self.path)
        self.assertEqual(page.status_code, 200)
        self.assertIn("House rules", page.text)
        self.assertIn("noindex", page.headers["X-Robots-Tag"])
        answer = self.ask()
        self.assertIn("Look in your mail", answer.text)
        request = self.requests()
        self.assertEqual(request.state, "0_sent")
        self.assertEqual(request.user_id, self.ann)
        self.assertTrue(request.pan_valid_until)
        signer = request.signer_ids
        # The page does not give the link to sign away: it is in the mail only.
        self.assertNotIn(signer.access_token, answer.text)
        self.assertNotIn(signer.access_token, answer.url)
        self.assertNotIn("/sign_oca/", answer.text)
        mail = self.mails("vera@example.com")
        sent = self.env["mail.mail"].sudo().search([("mail_message_id", "=", mail.id)])
        self.assertIn(signer.access_url, sent.body_html)
        self.assertEqual(sent.recipient_ids, signer.partner_id)
        # Nor does the sender read it.
        self.assertNotIn(signer.access_token, mail.body)

        info = self.sign(signer)
        self.assertEqual(info["pan_sign"]["signer"], "Vera Visitor")
        self.assertEqual(info["partner"]["name"], "Vera Visitor")
        self.env.invalidate_all()
        self.assertEqual(request.state, "2_signed")
        self.assertEqual(signer.partner_id.name, "Vera Visitor")
        pdf = PdfReader(BytesIO(base64.b64decode(request.pan_signed_pdf)))
        text = " ".join(pdf.pages[-1].extract_text().split())
        self.assertIn("typed a name and an email address on a public page", text)
        self.assertIn("Nobody checked the name", text)
        self.assertIn("Asked for on a public link", text)

    def test_nothing_the_visitor_typed_is_in_the_mail(self):
        """Or this page mails any text to anybody, in our name."""
        name = "Buy now at spam.example.net"
        self.ask(name=name)
        mail = self.mails("vera@example.com")
        self.assertEqual(len(mail), 1)
        self.assertNotIn("spam", mail.body + mail.subject + (mail.record_name or ""))
        sent = (
            self.env["mail.mail"].sudo().search([("mail_message_id", "in", mail.ids)])
        )
        self.assertNotIn("spam", " ".join(m.body_html or "" for m in sent))
        self.assertNotIn("spam", self.requests().signer_ids.partner_id.display_name)
        # Nor in a reminder.
        self.requests().action_pan_send_again()
        for message in self.mails("vera@example.com"):
            self.assertNotIn("spam", message.body + message.subject)

    def test_one_address_only(self):
        for email in (
            "",
            "vera",
            "a@example.com, b@example.com",
            "vera@example",
            "a@example.com\nBcc: b@example.com",
            "a@example.com;b@example.com",
        ):
            answer = self.ask(email=email)
            self.assertIn("Fill in one valid email address", answer.text, email)
        for name in ("", "   ", "x" * 101):
            self.assertIn("Fill in your name", self.ask(name=name).text)
        self.assertFalse(self.requests())

    def test_markup_is_text(self):
        answer = self.ask(name="<script>alert(1)</script>", email="nope")
        self.assertNotIn("<script>alert(1)", answer.text)

    def test_asking_again_sends_the_same_copy(self):
        for _number in range(MAILS_PER_ADDRESS_A_DAY + 2):
            answer = self.ask()
        self.assertEqual(len(self.requests()), 1)
        self.assertEqual(self.share.copies, 1)
        self.assertEqual(len(self.mails("vera@example.com")), MAILS_PER_ADDRESS_A_DAY)
        self.assertIn("already got a link today", answer.text)

    def test_another_name_does_not_go_around_the_limit(self):
        for number in range(MAILS_PER_ADDRESS_A_DAY + 2):
            self.ask(name=f"Vera {number}", email="VERA@example.com")
        self.assertEqual(len(self.mails("vera@example.com")), MAILS_PER_ADDRESS_A_DAY)

    def test_one_visitor_does_not_mail_everybody(self):
        self.ask()
        log = self.env["sign.oca.request.log"].search(
            [("request_id", "=", self.requests().id), ("action", "=", "pan_sent")]
        )
        self.assertTrue(log.ip)
        log.sudo().copy_data()
        self.env["sign.oca.request.log"].sudo().create(
            [
                {
                    "request_id": log.request_id.id,
                    "action": "pan_sent",
                    "ip": log.ip,
                    "date": fields.Datetime.now(),
                }
                for _number in range(MAILS_PER_IP_AN_HOUR)
            ]
        )
        self.env.flush_all()
        answer = self.ask(email="wim@example.com")
        self.assertIn("Too many requests", answer.text)
        self.assertFalse(self.mails("wim@example.com"))

    def test_who_asked_cannot_be_replaced(self):
        """The audit trail says the signer asked for the copy themselves."""
        self.template.sudo().pan_may_replace = True
        self.ask()
        signer = self.requests().signer_ids
        with self.assertRaises(UserError):
            signer.with_user(signer.request_id.user_id)._pan_replace(
                self.env.user.partner_id
            )

    def test_a_known_contact(self):
        """Is used with the same name, and never renamed or shown."""
        self.ask(name="ann signer", email="ann@example.com")
        self.assertEqual(self.requests().signer_ids.partner_id, self.signer_a)
        self.ask(name="Somebody Else", email="ann@example.com")
        other = self.requests()[-1].signer_ids.partner_id
        self.assertNotEqual(other, self.signer_a)
        self.sign(self.requests()[-1].signer_ids)
        self.env.invalidate_all()
        self.assertEqual(self.signer_a.name, "Ann Signer")
        self.assertEqual(other.name, "Somebody Else")

    def test_a_wildcard_is_no_name(self):
        self.ask(name="%", email="ann@example.com")
        self.assertNotEqual(self.requests().signer_ids.partner_id, self.signer_a)

    def assertClosed(self):
        self.env.flush_all()
        self.assertIn("not in use any more", self.url_open(self.path).text)
        count = len(self.requests())
        # Somebody who had the page open still.
        self.url_open(self.path, data={"name": "V", "email": "v@example.com"})
        with patch.object(IrHttp, "_verify_request_recaptcha_token", create=True):
            self.assertTrue(self.share._pan_ask("V", "v@example.com"))
        self.assertEqual(len(self.requests()), count)

    def test_stopped(self):
        self.share.action_stop()
        self.assertClosed()

    def test_past_its_day(self):
        self.share.valid_until = fields.Date.today() - timedelta(days=2)
        self.assertClosed()

    def test_all_copies_used(self):
        self.share.max_copies = 1
        self.env.flush_all()
        self.ask()
        self.assertEqual(self.share.state, "full")
        self.assertClosed()

    def test_the_template_is_archived(self):
        self.template.active = False
        self.assertClosed()

    def test_a_template_with_a_second_signer(self):
        """The visitor hears that it does not work, and nobody gets a mail."""
        self.add_field(self.env.ref("pan_sign.sign_role_signer_2"))
        self.env.flush_all()
        with self.assertLogs("odoo.addons.pan_sign.controllers.main", "WARNING"):
            answer = self.ask()
        self.assertIn("This does not work now", answer.text)
        self.assertFalse(self.requests())
        self.assertFalse(self.mails("vera@example.com"))
        self.assertEqual(self.share.copies, 0)

    def test_another_token(self):
        for token in ("x", self.share.sudo().access_token[:-1], "0" * 32):
            page = self.url_open(f"/pan_sign/share/{self.share.id}/{token}")
            self.assertIn("This link does not work", page.text)
            self.assertNotIn("House rules", page.text)
        page = self.url_open("/pan_sign/share/999999/x")
        self.assertIn("This link does not work", page.text)

    def test_a_form_of_another_site(self):
        answer = self.url_open(
            self.path, data={"name": "Vera", "email": "vera@example.com"}
        )
        self.assertEqual(answer.status_code, 400)
        self.assertFalse(self.requests())

    def test_the_captcha_is_asked(self):
        def refuse(_self, action):
            self.assertEqual(action, "pan_sign_share")
            raise UserError("You look like a robot")

        with patch.object(
            self.env.registry["ir.http"], "_verify_request_recaptcha_token", refuse
        ):
            answer = self.ask()
        self.assertIn("You look like a robot", answer.text)
        self.assertFalse(self.requests())
        self.assertIn('data-captcha="pan_sign_share"', self.url_open(self.path).text)


@tagged("post_install", "-at_install")
class TestShareRights(ShareCase, TransactionCase):
    def test_who_may_share(self):
        """Who may change the template, and nobody in the name of somebody else."""
        Share = self.env["pan.sign.share"]
        with self.assertRaises(AccessError):
            Share.with_user(self.bob).create({"template_id": self.template.id})
        for vals in (
            {"user_id": self.bob.id},
            {"access_token": "known"},
            {"copies": -5},
            {"company_id": self.env.company.id},
        ):
            with self.assertRaises(AccessError):
                Share.with_user(self.ann).create(
                    {"template_id": self.template.id, **vals}
                )
            with self.assertRaises(AccessError):
                self.share.with_user(self.ann).write(vals)
        with self.assertRaises(AccessError):
            self.share.with_user(self.ann).write({"template_id": self.template.id})

    def test_the_link_is_for_its_maker(self):
        with self.assertRaises(AccessError):
            self.share.with_user(self.bob).read(["url"])
        with self.assertRaises(AccessError):
            self.share.with_user(self.bob).action_stop()
        with self.assertRaises(AccessError):
            self.share.with_user(self.ann).read(["access_token"])
        self.assertTrue(self.share.with_user(self.boss).url)
        self.share.with_user(self.boss).action_stop()
        self.assertEqual(self.share.state, "stopped")

    def test_a_template_its_maker_may_not_read_any_more(self):
        self.assertEqual(self.share.state, "open")
        self.template.sudo().write(
            {"pan_user_id": self.bob.id, "pan_user_ids": [(6, 0, self.bob.ids)]}
        )
        share = self.share.with_user(self.env.ref("base.public_user")).sudo()
        self.assertEqual(share.state, "stopped")
        self.assertIn("not in use", share._pan_ask("Vera Visitor", "vera@example.com"))
        self.assertFalse(self.requests())
        self.template.sudo().pan_user_ids = [(4, self.ann.id)]
        self.assertEqual(share.state, "open")

    def test_a_maker_who_left_the_company(self):
        other = self.env["res.company"].create({"name": "Elsewhere"})
        self.ann.write({"company_ids": [(6, 0, other.ids)], "company_id": other.id})
        self.assertEqual(self.share.sudo().state, "stopped")

    def test_the_responsible_stops_a_link_of_another(self):
        self.template.sudo().pan_user_id = self.bob
        theirs = self.share.with_user(self.bob)
        self.assertIn(theirs, self.template.with_user(self.bob).pan_share_ids)
        self.assertFalse(theirs.url)
        self.assertTrue(self.share.url)
        with self.assertRaises(AccessError):
            theirs.read(["access_token"])
        for vals in ({"max_copies": 1000}, {"valid_until": "2099-01-01"}):
            with self.assertRaises(AccessError):
                theirs.write(vals)
        theirs.action_stop()
        self.assertEqual(self.share.state, "stopped")
        with self.assertRaises(AccessError):
            self.share.stopped = False

    def test_one_signer(self):
        self.add_field(self.env.ref("pan_sign.sign_role_signer_2"))
        with self.assertRaises(UserError):
            self.share.copy({"template_id": self.template.id})
        empty = self.template.copy({"name": "Empty"})
        empty.item_ids.unlink()
        with self.assertRaises(UserError):
            self.env["pan.sign.share"].create({"template_id": empty.id})
        with self.assertRaises(ValidationError):
            self.env["pan.sign.share"].create({})

    def test_the_button_gives_the_same_link(self):
        template = self.template.with_user(self.ann)
        self.assertEqual(template.action_pan_share()["res_id"], self.share.id)
        self.share.action_stop()
        self.assertNotEqual(template.action_pan_share()["res_id"], self.share.id)

    def test_looking_at_the_window_opens_nothing(self):
        self.share.action_stop()
        template = self.template.with_user(self.ann)
        window = template.action_pan_share()
        self.assertFalse(window["res_id"])
        self.assertEqual(template.pan_share_ids, self.share)
        shares = self.env["pan.sign.share"].with_user(self.ann)
        with Form(shares.with_context(**window["context"])) as form:
            form.max_copies = 5
        share = template.pan_share_ids - self.share
        self.assertEqual((share.max_copies, share.state), (5, "open"))
        self.assertEqual(share.action_open()["res_id"], share.id)

    def test_what_cannot_be_shared_is_told_before_the_window(self):
        self.share.action_stop()
        self.add_field(self.env.ref("pan_sign.sign_role_signer_2"))
        with self.assertRaises(UserError):
            self.template.with_user(self.ann).action_pan_share()

    def test_where_a_request_came_from_is_not_typed(self):
        with self.assertRaises(AccessError):
            self.env["sign.oca.request"].with_user(self.ann).create(
                {
                    "name": "X",
                    "data": base64.b64encode(self.pdf),
                    "pan_share_id": self.share.id,
                }
            )
        self.share._pan_ask("Vera Visitor", "vera@example.com")
        request = self.requests().with_user(self.ann)
        for vals in ({"pan_share_id": False},):
            with self.assertRaises(AccessError):
                request.write(vals)
        with self.assertRaises(AccessError):
            request.signer_ids.write({"pan_typed_name": "Vera"})
        # A copy of it is a request of who copies it.
        self.assertFalse(request.copy().sudo().pan_share_id)

    def test_the_template_is_deleted(self):
        self.share._pan_ask("Vera Visitor", "vera@example.com")
        self.template.sudo().unlink()
        self.assertEqual(self.share.state, "stopped")
        self.assertEqual(self.requests().state, "0_sent")

    def test_the_language_of_the_visitor(self):
        self.env["res.lang"]._activate_lang("nl_NL")
        self.share.with_context(lang="nl_NL")._pan_ask("Vera", "vera@example.com")
        self.assertEqual(self.requests().signer_ids.partner_id.lang, "nl_NL")


@tagged("post_install", "-at_install")
class TestShareFields(ShareCase, TransactionCase):
    def linked(self, path, **vals):
        return self.env["sign.oca.field"].create(
            {
                "name": f"Linked {path}",
                "field_type": "text",
                "pan_link": "signer",
                "pan_path": path,
                **vals,
            }
        )

    def place(self, field, read_only=True):
        [item] = self.template.pan_add_items(
            [{"field_id": field.id, "role_id": self.role.id, "position_y": 20}]
        )
        self.template.pan_update_items({item["id"]: {"pan_read_only": read_only}})
        return item["id"]

    def sent(self, name="Vera Visitor", email="vera@example.com"):
        self.assertFalse(self.share._pan_ask(name, email))
        return self.requests()[-1:]

    def test_a_read_only_name_is_what_the_visitor_typed(self):
        self.place(self.env.ref("sign_oca.sign_field_name"))
        request = self.sent()
        values = [i.get("pan_value") for i in request._pan_asked_items().values()]
        self.assertIn("Vera Visitor", values)
        self.assertNotIn("vera@example.com", values)
        self.assertFalse(request.pan_altered)

    def test_what_nobody_knows_of_a_visitor_is_not_read_only(self):
        city = self.place(self.linked("city"))
        with self.assertRaisesRegex(UserError, "Nobody knows who opens"):
            self.share._pan_ask("Vera Visitor", "vera@example.com")
        with self.assertRaisesRegex(UserError, "Nobody knows who opens"):
            self.env["pan.sign.share"].with_user(self.ann).create(
                {"template_id": self.template.id}
            )
        self.template.pan_update_items({city: {"pan_read_only": False}})
        self.assertEqual(self.sent().state, "0_sent")

    def test_an_offer_has_the_rights_of_who_made_the_link(self):
        """The visitor has no rights, and Odoo has too many."""
        self.signer_a.city = "Utrecht"
        self.place(self.linked("city"), read_only=False)
        email = self.signer_a.email
        visitor = self.env.ref("base.public_user")
        groups = patch.object(
            self.env["res.partner"]._fields["city"], "groups", "base.group_system"
        )
        with groups:
            self.assertFalse(
                self.share.with_user(visitor).sudo()._pan_ask(self.signer_a.name, email)
            )
        request = self.requests()[-1:]
        self.assertEqual(request.signer_ids.partner_id, self.signer_a)
        values = [i.get("pan_value") for i in request._pan_asked_items().values()]
        self.assertNotIn("Utrecht", values)
        request.cancel()
        self.assertFalse(
            self.share.with_user(visitor).sudo()._pan_ask(self.signer_a.name, email)
        )
        values = [
            i.get("pan_value") for i in self.requests()[-1:]._pan_asked_items().values()
        ]
        self.assertIn("Utrecht", values)
