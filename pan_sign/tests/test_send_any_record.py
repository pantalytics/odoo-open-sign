from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from .common import TemplateCase


@tagged("post_install", "-at_install")
class TestSendAnyRecord(TemplateCase, TransactionCase):
    def window(self, record, user=None, **values):
        return (
            self.env["pan.sign.send"]
            .with_user(user or self.ann)
            .with_context(active_model=record._name, active_id=record.id)
            .create(values)
        )

    def test_which_models(self):
        offered = self.env["pan.sign.send"].with_user(self.ann).pan_sign_offered
        self.assertTrue(offered("res.partner"))
        for model in (
            "sign.oca.request",
            "sign.oca.template",
            "ir.attachment",
            "mail.message",
            "res.users",
            "res.config.settings",
            "pan.sign.send",
            "res.country",
            "no.such.model",
        ):
            with self.subTest(model=model):
                self.assertFalse(offered(model))
        outsider = new_test_user(self.env, "make_out", "base.group_user")
        self.assertFalse(
            self.env["pan.sign.send"]
            .with_user(outsider)
            .sudo(False)
            .browse()
            .with_user(outsider)
            .pan_sign_offered("res.partner")
        )

    def test_the_contact_itself_signs(self):
        wizard = self.window(self.signer_a)
        self.assertEqual(wizard.signer_ids.partner_id, self.signer_a)

    def test_who_the_record_is_about(self):
        propose = self.env["pan.sign.send"]._proposed_signers
        self.assertEqual(propose(self.signer_b), self.signer_b)
        if "hr.employee" in self.env:
            employee = self.env["hr.employee"].create(
                {"name": "Emma", "work_contact_id": self.signer_b.id}
            )
            self.assertEqual(propose(employee), self.signer_b)

    def test_only_a_record_the_sender_reads(self):
        self.env["ir.rule"].create(
            {
                "name": "Not this one",
                "model_id": self.env["ir.model"]._get_id("res.partner"),
                "domain_force": f"[('id', '!=', {self.record.id})]",
            }
        )
        with self.assertRaises(AccessError):
            self.window(self.record)

    def test_with_a_template(self):
        self.template.sudo().model_id = self.env["ir.model"]._get("res.partner")
        wizard = self.window(self.signer_a)
        self.assertTrue(wizard.has_template)
        wizard.source = "template"
        wizard.template_id = self.template
        wizard._onchange_template_id()
        self.assertEqual(wizard.signer_ids.role_id, self.role)
        self.assertEqual(wizard.signer_ids.partner_id, self.signer_a)
        wizard.action_send()
        request = self.env["sign.oca.request"].search(
            [("template_id", "=", self.template.id)]
        )
        self.assertEqual(request.record_ref, self.signer_a)
        self.assertEqual(request.state, "0_sent")

    def test_a_template_of_another_model(self):
        self.template.sudo().model_id = self.env["ir.model"]._get("res.country")
        wizard = self.window(self.signer_a)
        wizard.write({"source": "template", "template_id": self.template.id})
        with self.assertRaises(UserError):
            wizard.action_send()

    def test_a_report_of_another_model(self):
        report = self.env["ir.actions.report"].search(
            [("model", "!=", "res.partner"), ("report_type", "=", "qweb-pdf")], limit=1
        )
        wizard = self.window(self.signer_a)
        wizard.write({"source": "report", "report_id": report.id})
        with self.assertRaises(UserError):
            wizard.action_send()

    def test_sign_now(self):
        me = self.ann.partner_id
        wizard = self.window(
            self.record,
            source="upload",
            name="Agreement",
            upload=self.pdf_attachment.datas,
            signer_ids=[
                (5, 0, 0),
                (0, 0, {"partner_id": me.id, "sequence": 1}),
                (0, 0, {"partner_id": self.signer_a.id, "sequence": 2}),
            ],
        )
        self.assertTrue(wizard.is_signer)
        action = wizard.action_sign_now()
        self.assertEqual(action["type"], "ir.actions.act_url")
        self.assertFalse(self.mails_to(me))
        self.assertEqual(len(self.mails_to(self.signer_a)), 1)
