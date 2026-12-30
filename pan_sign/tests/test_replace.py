import base64
import json

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from .common import SignerCase, TemplateCase, pdf_of


class ReplaceCase(TemplateCase):
    def out(self, partners=None, **values):
        partners = partners or self.signer_a
        template = self.template
        if len(partners) > 1:
            template = self.make_template(self.role, self.other_role)
        request = self.draft(
            partners, template=template, **dict({"pan_may_replace": True}, **values)
        )
        request.action_send()
        return request

    def replace(self, signer, partner, email=None, user=None, change=True):
        wizard = (
            self.env["pan.sign.replace"]
            .with_user(user or self.ann)
            .create({"signer_id": signer.id, "partner_id": partner.id})
        )
        if email:
            wizard.email = email
            wizard.change_email = change
        return wizard.action_replace()


@tagged("post_install", "-at_install")
class TestReplace(ReplaceCase, TransactionCase):
    def test_somebody_else_signs(self):
        request = self.out()
        old = request.signer_ids
        token = old.sudo().access_token
        self.replace(old, self.signer_b)
        new = request.signer_ids
        self.assertEqual(new.partner_id, self.signer_b)
        self.assertNotEqual(old, new)
        self.assertNotIn(token, (new.sudo().access_token, old.sudo().access_token))
        self.assertEqual(len(self.mails_to(self.signer_b)), 1)
        log = self.logs(request).filtered(lambda x: x.action == "pan_replaced")
        self.assertEqual(
            log.pan_note,
            "Ann Signer <ann@example.com> > Bob Signer <bob@example.com>",
        )
        self.assertEqual(log.uid, self.ann)
        first = self.logs(request).filtered("signer_id")[:1]
        self.assertEqual(first.signer_id.partner_id, self.signer_a)
        self.assertFalse(old.sudo()._pan_is_open())
        self.sign_all(new)
        self.assertEqual(request.state, "2_signed")
        self.assertFalse(request.pan_altered)

    def test_another_address(self):
        request = self.out()
        old = request.signer_ids
        with self.assertRaises(UserError):
            self.replace(old, self.signer_a)
        self.replace(
            old, self.signer_a, "ann.new@example.com", self.sender_with_contacts()
        )
        new = request.signer_ids
        self.assertNotEqual(old, new)
        self.assertEqual(new.sudo().pan_email, "ann.new@example.com")
        self.assertEqual(self.signer_a.email, "ann.new@example.com")

    def test_the_address_has_to_be_one(self):
        request = self.out()
        old = request.signer_ids
        ann = self.sender_with_contacts()
        for text in ("by phone", "ann@example", "a@example.com, b@example.com", " "):
            with self.assertRaises(UserError):
                self.replace(old, self.signer_a, text, ann)
        self.assertEqual(self.signer_a.email, "ann@example.com")
        self.assertEqual(request.signer_ids, old)
        self.assertTrue(old.sudo()._pan_is_open())

    def test_the_contact_changes_only_when_asked(self):
        request = self.out()
        ann = self.sender_with_contacts()
        with self.assertRaisesRegex(UserError, "bob@example.com"):
            self.replace(
                request.signer_ids, self.signer_b, "b@example.com", ann, change=False
            )
        self.assertEqual(self.signer_b.email, "bob@example.com")
        self.signer_b.email = False
        self.replace(
            request.signer_ids, self.signer_b, "b@example.com", ann, change=False
        )
        self.assertEqual(self.signer_b.email, "b@example.com")

    def sender_with_contacts(self):
        self.ann.group_ids = [(4, self.env.ref("base.group_partner_manager").id)]
        return self.ann

    def test_off_unless_the_request_says_so(self):
        request = self.out(pan_may_replace=False)
        with self.assertRaises(UserError):
            self.replace(request.signer_ids, self.signer_b)
        with self.assertRaises(UserError):
            request.pan_may_replace = True

    def test_only_the_sender(self):
        request = self.out()
        for user in (self.bob, self.env.ref("base.user_admin")):
            with self.assertRaises(AccessError):
                request.signer_ids.with_user(user).action_pan_replace()
            with self.assertRaises(AccessError):
                request.signer_ids.with_user(user)._pan_replace(self.signer_b)

    def test_not_who_signed(self):
        request = self.out(self.signer_a | self.signer_b)
        signed = request.signer_ids.filtered(lambda s: s.partner_id == self.signer_a)
        self.sign_all(signed)
        cara = self.env["res.partner"].create(
            {"name": "Cara", "email": "c@example.com"}
        )
        with self.assertRaises(UserError):
            self.replace(signed, cara)
        self.replace(request.signer_ids - signed, cara)
        self.assertEqual(request.signer_ids.partner_id, self.signer_a | cara)
        self.sign_all(request.signer_ids - signed)
        self.assertEqual(request.state, "2_signed")

    def test_in_order_keeps_the_place(self):
        request = self.out(self.signer_a | self.signer_b, pan_in_order=True)
        first, second = request.signer_ids.sorted("pan_sequence")
        cara = self.env["res.partner"].create(
            {"name": "Cara", "email": "c@example.com"}
        )
        self.replace(second, cara)
        # Asked when it is their turn.
        self.assertFalse(self.mails_to(cara))
        self.sign_all(first)
        self.assertEqual(len(self.mails_to(cara)), 1)
        self.assertFalse(self.mails_to(self.signer_b))

    def test_who_was_replaced_sees_nothing_any_more(self):
        request = self.out(self.bob.partner_id)
        mine = self.env["sign.oca.request"].with_user(self.bob)
        self.assertIn(request, mine.search([]))
        self.replace(request.signer_ids, self.signer_b)
        self.assertNotIn(request, mine.search([]))
        with self.assertRaises(AccessError):
            mine.browse(request.id).read(["name"])

    def reads(self, user, request):
        """What this user finds of the request."""
        found = [("request_id", "=", request.id)]
        env = self.env(user=user.id)
        log = env["sign.oca.request.log"].search(found).mapped("action")
        return {
            "request": bool(env["sign.oca.request"].search([("id", "=", request.id)])),
            "signers": bool(env["sign.oca.request.signer"].search(found)),
            "documents": bool(env["pan.sign.document"].search(found)),
            "log": bool(log),
            "values": "pan_saved" in log,
        }

    def test_following_gives_a_signer_no_more_than_signing(self):
        name = self.env.ref("sign_oca.sign_field_name")
        template = self.make_template(self.role, self.other_role)
        partners = self.signer_a | self.bob.partner_id
        request = self.draft(
            partners, template=template, pan_in_order=True, pan_may_replace=True
        )
        [item] = request.pan_add_items(
            [{"field_id": name.id, "role_id": self.role.id, "width": 40}]
        )
        request.pan_update_items({item["id"]: {"pan_read_only": True}})
        file = base64.b64encode(pdf_of("Annex"))
        self.env["pan.sign.document"].with_user(self.ann).create(
            {"request_id": request.id, "name": "Annex", "file": file}
        )
        cara = new_test_user(self.env, "make_cara", "sign_oca.sign_oca_group_user")
        request.message_subscribe((self.bob | cara).partner_id.ids)
        nothing = dict.fromkeys(self.reads(self.bob, request), False)
        everything = dict.fromkeys(nothing, True)
        self.assertEqual(self.reads(self.bob, request), nothing, "a draft")
        request.action_send()
        self.assertIn("pan_saved", self.actions(request))
        request.with_user(self.bob).message_subscribe(self.bob.partner_id.ids)
        early = dict(everything, documents=False, values=False)
        self.assertEqual(self.reads(self.bob, request), early)
        self.assertEqual(self.reads(cara, request), everything, "follows only")
        self.assertEqual(self.reads(self.ann, request), everything, "sent it")
        first, second = request.signer_ids.sorted("pan_sequence")
        self.sign_all(first)
        self.env.invalidate_all()
        self.assertEqual(
            self.reads(self.bob, request), dict(everything, values=False), "their turn"
        )
        self.replace(second, self.signer_b)
        self.assertNotIn(self.bob.partner_id, request.message_partner_ids)
        self.assertIn(cara.partner_id, request.message_partner_ids)
        self.assertEqual(self.reads(self.bob, request), nothing, "replaced")
        request.message_subscribe(self.bob.partner_id.ids)
        self.assertEqual(self.reads(self.bob, request), nothing, "follows again")

    def test_who_goes_on_following_after_being_replaced(self):
        """The sender. Whoever sends it is no less than that by signing too."""
        both = self.ann.partner_id | self.bob.partner_id
        request = self.out(both)
        request.message_subscribe(both.ids)
        self.replace(
            request.signer_ids.filtered(lambda s: s.partner_id == self.ann.partner_id),
            self.signer_b,
        )
        self.assertIn(self.ann.partner_id, request.message_partner_ids)
        self.assertTrue(self.reads(self.ann, request)["log"])

    def test_nothing_to_sign_in_the_inbox(self):
        reader = new_test_user(
            self.env, "inbox_out", "base.group_user", notification_type="inbox"
        )
        reader.partner_id.email = "inbox_out@example.com"
        request = self.out(reader.partner_id)
        request.action_pan_remind()
        other = self.out(reader.partner_id)
        unread = [
            ("res_partner_id", "=", reader.partner_id.id),
            ("is_read", "=", False),
        ]
        notifications = self.env["mail.notification"]
        self.assertEqual(notifications.search_count(unread), 3)
        self.replace(request.signer_ids, self.signer_b)
        left = notifications.search(unread)
        self.assertEqual(left.mail_message_id, other.signer_ids.sudo().pan_last_mail_id)

    def test_the_button_to_sign_says_why_not(self):
        partners = self.signer_a | self.bob.partner_id
        request = self.out(partners, pan_in_order=True)
        mine = request.signer_ids.filtered(
            lambda s: s.partner_id == self.bob.partner_id
        ).with_user(self.bob)
        with self.assertRaisesRegex(UserError, "not your turn"):
            mine.sign()
        with self.assertRaisesRegex(UserError, "not your turn"):
            request.with_user(self.bob).sign()
        self.sign_all(request.signer_ids - mine.with_env(self.env))
        self.assertEqual(mine.sign()["type"], "ir.actions.act_url")
        yesterday = fields.Date.subtract(fields.Date.today(), days=2)
        request.sudo().pan_valid_until = yesterday
        with self.assertRaisesRegex(UserError, "could be signed until"):
            mine.sign()
        request.sudo().pan_valid_until = False
        request.cancel()
        with self.assertRaisesRegex(UserError, "closed"):
            mine.sign()
        draft = self.draft(self.ann.partner_id)
        with self.assertRaisesRegex(UserError, "not sent yet"):
            draft.signer_ids.sign()


@tagged("post_install", "-at_install")
class TestReplacePortal(ReplaceCase, SignerCase, HttpCase):
    def test_the_old_link_is_dead(self):
        request = self.out()
        old = request.signer_ids.sudo()
        url = old.access_url
        base = f"{old.id}/{old.access_token}"
        self.assertEqual(self.url_open(f"/sign_oca/content/{base}").status_code, 200)
        self.replace(old, self.signer_b)
        for path in (f"/sign_oca/content/{base}", f"/pan_sign/refuse/{base}"):
            self.assertNotIn(
                "application/pdf", self.url_open(path).headers["Content-Type"]
            )
        self.assertNotIn("sign_oca_backend", self.url_open(url).text)
        self.sign(request.signer_ids.sudo())
        self.assertEqual(request.state, "2_signed")

    def test_the_answer_says_that_nothing_was_signed(self):
        request = self.out(self.signer_a | self.signer_b, pan_in_order=True)
        first, second = request.signer_ids.sorted("pan_sequence").sudo()

        def answer(signer):
            signer._portal_ensure_token()
            return self.url_open(
                f"/sign_oca/sign/{signer.id}/{signer.access_token}",
                data=json.dumps({"params": {"items": {}}}),
                headers={"Content-Type": "application/json"},
            ).json()["result"]

        told = answer(second)
        # The browser goes to the page that explains it.
        self.assertEqual(told["url"], second.access_url)
        self.assertIn("not your turn", told["pan_not_signed"])
        self.sign(first)
        # The answer was lost on the way: this one was signed.
        self.assertNotIn("pan_not_signed", answer(first))
        request.sudo().pan_valid_until = "2020-01-01"
        self.assertIn("could be signed until", answer(second)["pan_not_signed"])
        request.sudo().pan_valid_until = False
        request.cancel()
        self.assertIn("closed", answer(second)["pan_not_signed"])
        self.assertFalse(second.signed_on)

    def test_who_was_replaced_gets_nothing(self):
        """Also logged in, with the button of the first mail in the inbox."""
        portal = new_test_user(self.env, "out_portal", "base.group_portal")
        portal.partner_id.email = "out@example.com"
        for user in (self.bob, portal):
            request = self.out(user.partner_id)
            old = request.signer_ids.sudo()
            self.replace(old, self.signer_b)
            # Whatever token it still has or gets.
            self.assertFalse(old.access_token)
            old.access_token = "again"
            self.sign(request.signer_ids.sudo())
            self.assertEqual(request.state, "2_signed")
            self.assertFalse(old._pan_may_read())
            self.authenticate(user.login, user.login)
            base = f"{old.id}/again"
            for path in (
                f"/pan_sign/open/{old.id}",
                f"/pan_sign/signed/{base}",
                f"/pan_sign/signed/{base}/1",
                f"/pan_sign/refuse/{base}",
            ):
                with self.subTest(user=user.login, path=path):
                    self.assertEqual(self.url_open(path).status_code, 404)
            for path in (f"/sign_oca/content/{base}", f"/my/sign_requests/{old.id}"):
                answer = self.url_open(path)
                self.assertNotIn("application/pdf", answer.headers["Content-Type"])
            for path in ("info", "sign"):
                answer = self.url_open(
                    f"/sign_oca/{path}/{base}",
                    data=json.dumps({"params": {"items": {}}}),
                    headers={"Content-Type": "application/json"},
                )
                self.assertNotIn("signatory", answer.text)
                self.assertNotIn('"items"', answer.text)
            self.authenticate(None, None)

    def test_who_was_replaced_does_nothing_over_rpc(self):
        request = self.out(self.bob.partner_id)
        old = request.signer_ids
        self.replace(old, self.signer_b)
        mine = old.with_user(self.bob)
        for call in (mine.get_info, lambda: mine.action_sign({})):
            with self.assertRaises(AccessError):
                call()
