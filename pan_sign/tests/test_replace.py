import json

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from .common import SignerCase, TemplateCase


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
