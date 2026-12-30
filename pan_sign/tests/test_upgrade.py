import base64

from lxml import etree

from odoo.modules.module import Manifest
from odoo.tests import TransactionCase, new_test_user, tagged
from odoo.tools.convert import convert_file

from ..hooks import open_to_administrators
from .common import PanSignCase, sample_pdf, signature_png

# Records an administrator may delete: ours, and those of sign_oca that we write on.
OURS = (
    "sign.oca.role",
    "sign.oca.field",
    "sign.oca.template",
    "pan.sign.tag",
    "mail.template",
    "ir.cron",
    "ir.ui.menu",
)
THEIRS = (
    "sign_oca.sign_oca_request_act_window",
    "sign_oca.sign_oca_template_generate_act_window",
    "sign_oca.sign_oca_request_menu",
    "sign_oca.sign_oca_settings_menu",
    "sign_oca.sign_oca_root_menu",
    "sign_oca.sign_field_signature",
    "sign_oca.sign_field_name",
)


@tagged("post_install", "-at_install")
class TestUpgrade(PanSignCase, TransactionCase):
    def delete_all(self):
        """Delete them all, and return the names they had."""
        ours = self.env["ir.model.data"].search(
            [("module", "=", "pan_sign"), ("model", "in", OURS)]
        )
        names = ours.mapped("complete_name")
        self.assertGreaterEqual(len(names), 10)
        for name in [*names, *THEIRS]:
            record = self.env.ref(name, raise_if_not_found=False)
            if record:
                record.unlink()
        return [*names, *THEIRS]

    def upgrade(self):
        for file in Manifest.for_addon("pan_sign")["data"]:
            convert_file(self.env, "pan_sign", file, {}, mode="update")

    def test_deleted_records_stay_deleted_and_the_upgrade_goes_on(self):
        names = self.delete_all()
        self.upgrade()
        back = [n for n in names if self.env.ref(n, raise_if_not_found=False)]
        self.assertEqual(back, [])

    def test_changed_records_stay_as_they_were_made(self):
        invite = self.env.ref("pan_sign.mail_template_sign_invite")
        cron = self.env.ref("pan_sign.ir_cron_sign_reminders")
        invite.subject = "Our own subject"
        cron.interval_number = 6
        self.upgrade()
        self.assertEqual((invite.subject, cron.interval_number), ("Our own subject", 6))

    def test_the_administrator_finds_sign_after_installing(self):
        admin = self.env.ref("base.user_admin")
        self.assertTrue(admin.has_group("sign_oca.sign_oca_group_admin"))
        menu = self.env.ref("sign_oca.sign_oca_root_menu")
        self.assertIn(
            menu.id, self.env["ir.ui.menu"].with_user(admin).load_menus(False)
        )
        self.assertEqual(menu.web_icon, "pan_sign,static/description/icon.png")

    def test_rights_handed_out_by_hand_stay_as_they_are(self):
        group = self.env.ref("sign_oca.sign_oca_group_admin")
        internal = self.env["res.users"].search([("share", "=", False)])
        internal.write({"group_ids": [(3, group.id)]})
        user = new_test_user(self.env, "signs", "sign_oca.sign_oca_group_user")
        open_to_administrators(self.env)
        self.assertFalse((internal - user).filtered(lambda u: u in group.all_user_ids))

    def test_the_send_buttons_of_a_template_open_the_same_window(self):
        template = self.env["sign.oca.template"].create({"name": "Contract"})
        for kind, buttons in (("form", 1), ("kanban", 2), ("list", 2)):
            arch = etree.fromstring(template.get_view(view_type=kind)["arch"])
            found = arch.xpath("//button[@name='action_pan_send'][@type='object']")
            self.assertEqual(len(found), buttons, kind)
        action = template.with_context(default_sign_now=1).action_pan_send()
        self.assertEqual(action["context"]["default_template_id"], template.id)
        self.assertTrue(action["context"]["default_sign_now"])

    def test_sending_and_signing_go_on_without_them(self):
        self.delete_all()
        partners = self.signer_a | self.signer_b
        wizard = (
            self.env["pan.sign.send"]
            .with_context(pan_sign_no_record=True)
            .create(
                {
                    "name": "Without",
                    "upload": base64.b64encode(sample_pdf()),
                    "signer_ids": [(0, 0, {"partner_id": p.id}) for p in partners],
                }
            )
        )
        request = self.env["sign.oca.request"].browse(wizard.action_send()["res_id"])
        self.assertEqual(request.state, "0_sent")
        self.assertEqual(len(request.signer_ids.role_id), 2)
        request.action_pan_remind()
        for signer in request.signer_ids:
            values = {"signature": signature_png(), "text": "Ann"}
            signer.action_sign(
                {
                    key: dict(item, value=values[item["field_type"]])
                    for key, item in request.signatory_data.items()
                }
            )
        self.assertEqual(request.state, "2_signed")
        dates = [
            i["value"]
            for i in request.signatory_data.values()
            if i["default_value"] == "pan_date"
        ]
        self.assertEqual(dates, [signer._pan_today() for signer in request.signer_ids])
