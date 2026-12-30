from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..wizards import pan_sign_many
from .common import TemplateCase


@tagged("post_install", "-at_install")
class TestMany(TemplateCase, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.people = cls.env["res.partner"].create(
            [{"name": f"Person {n}", "email": f"p{n}@example.com"} for n in range(3)]
        )

    def wizard(self, template=None, partners=None, **values):
        partners = self.people if partners is None else partners
        return (
            self.env["pan.sign.many"]
            .with_user(self.ann)
            .with_context(active_model="res.partner", active_ids=partners.ids)
            .create(dict({"template_id": (template or self.template).id}, **values))
        )

    def test_each_gets_their_own(self):
        action = self.wizard().action_send()
        requests = self.env["sign.oca.request"].search(action["domain"])
        self.assertEqual(len(requests), 3)
        self.assertEqual(requests.signer_ids.partner_id, self.people)
        self.assertEqual(set(requests.mapped("state")), {"0_sent"})
        self.assertEqual(len(set(requests.mapped("pan_batch"))), 1)
        self.assertEqual(requests.user_id, self.ann)
        tokens = requests.signer_ids.sudo().mapped("access_token")
        self.assertEqual(len(set(tokens)), 3)
        mails = (
            self.env["mail.mail"]
            .sudo()
            .search([("mail_message_id", "in", self.mails_to(self.people).ids)])
        )
        self.assertEqual(set(mails.mapped("state")), {"outgoing"})

    def test_the_others_sign_all(self):
        template = self.make_template(self.role, self.other_role)
        wizard = self.wizard(template)
        self.assertEqual(wizard.signer_ids.role_id, self.other_role)
        with self.assertRaises(UserError):
            wizard.action_send()
        wizard.signer_ids.partner_id = self.signer_b
        action = wizard.action_send()
        requests = self.env["sign.oca.request"].search(action["domain"])
        for request in requests:
            self.assertEqual(len(request.signer_ids), 2)
            self.assertIn(self.signer_b, request.signer_ids.partner_id)

    def test_all_or_none(self):
        self.people[1].email = False
        before = self.env["sign.oca.request"].search_count([])
        with self.assertRaisesRegex(UserError, "Person 1"):
            self.wizard().action_send()
        self.assertEqual(self.env["sign.oca.request"].search_count([]), before)

    def test_a_limit(self):
        self.patch(pan_sign_many, "MAX_AT_ONCE", 2)
        with self.assertRaises(UserError):
            self.wizard().action_send()
        with self.assertRaises(UserError):
            self.wizard(partners=self.people.browse()).action_send()
        with self.assertRaises(UserError):
            self.wizard(partners=self.people[:1], in_person=True).action_send()

    def test_later(self):
        moment = fields.Datetime.now() + timedelta(days=1)
        action = self.wizard(scheduled_on=moment).action_send()
        requests = self.env["sign.oca.request"].search(action["domain"])
        self.assertEqual(set(requests.mapped("state")), {"1_draft"})
        self.assertTrue(all(requests.mapped("pan_scheduled_on")))
