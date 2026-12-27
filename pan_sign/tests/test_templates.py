import base64
from datetime import timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from .common import PanSignCase

GROUP = "sign_oca.sign_oca_group_user"


@tagged("post_install", "-at_install")
class TestTemplates(PanSignCase, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ann = new_test_user(cls.env, "sign_ann", GROUP)
        cls.bob = new_test_user(cls.env, "sign_bob", GROUP)
        cls.template = (
            cls.env["sign.oca.template"]
            .with_user(cls.ann)
            .create({"name": "Lease", "data": base64.b64encode(cls.pdf)})
        )
        cls.role = cls.env.ref("pan_sign.sign_role_signer_1")
        cls.env["sign.oca.template.item"].with_user(cls.ann).create(
            {
                "template_id": cls.template.id,
                "field_id": cls.env.ref("sign_oca.sign_field_signature").id,
                "role_id": cls.role.id,
                "position_x": 10,
                "position_y": 80,
                "width": 20,
                "height": 5,
            }
        )

    def test_a_template_is_changed_by_its_responsible_only(self):
        self.assertEqual(self.template.pan_user_id, self.ann)
        self.template.with_user(self.ann).name = "Lease 2"
        with self.assertRaises(AccessError):
            self.template.with_user(self.bob).name = "Mine"
        with self.assertRaises(AccessError):
            self.template.item_ids.with_user(self.bob).page = 2

    def test_only_for(self):
        found = self.env["sign.oca.template"].with_user(self.bob)
        self.assertIn(self.template, found.search([]))
        self.template.pan_user_ids = self.ann
        self.assertNotIn(self.template, found.search([]))
        self.template.pan_group_ids = self.env.ref(GROUP)
        self.assertIn(self.template, found.search([]))

    def test_request_from_template(self):
        tag = self.env["pan.sign.tag"].create({"name": "Rent"})
        self.template.write(
            {
                "pan_tag_ids": tag.ids,
                "pan_valid_days": 10,
                "pan_message": "<p>Read it</p>",
            }
        )
        wizard = (
            self.env["sign.oca.template.generate"]
            .with_user(self.bob)
            .with_context(default_template_id=self.template.id)
            .create(
                {
                    "message": self.template.pan_message,
                    "signer_ids": [
                        (
                            0,
                            0,
                            {
                                "role_id": self.role.id,
                                "partner_id": self.signer_a.id,
                            },
                        )
                    ],
                }
            )
        )
        defaults = wizard.default_get(["template_id", "message"])
        self.assertIn("Read it", defaults["message"])
        wizard.generate()
        request = self.env["sign.oca.request"].search(
            [("template_id", "=", self.template.id)]
        )
        self.assertEqual(len(request), 1)
        self.assertTrue(request.pan_managed)
        self.assertEqual(request.pan_tag_ids, tag)
        self.assertIn("Read it", request.pan_message)
        self.assertEqual(
            request.pan_valid_until,
            fields.Date.context_today(request) + timedelta(days=10),
        )
        self.assertEqual(request.state, "0_sent")

    def test_valid_until_is_a_day_of_the_sender(self):
        """Whoever asks, and wherever the code runs."""
        self.template.pan_valid_days = 1
        self.ann.tz = "Pacific/Auckland"
        with freeze_time("2026-06-10 13:00:00"):  # the 11th in Auckland
            template = self.template.with_user(self.ann)
            for tz in ("America/Los_Angeles", False):
                vals = template.with_context(tz=tz)._pan_request_vals()
                self.assertEqual(str(vals["pan_valid_until"]), "2026-06-12")
        request = self.send(self.signer_a, valid_until="2099-01-01")
        request.write({"pan_valid_until": "2026-06-10", "user_id": self.ann.id})
        for user_tz, moment, expired in (
            ("Pacific/Auckland", "2026-06-10 13:00:00", True),
            (False, "2026-06-10 23:00:00", False),
        ):
            self.ann.tz = user_tz
            with freeze_time(moment):
                for tz in ("America/Los_Angeles", "Pacific/Auckland"):
                    asks = request.with_context(tz=tz)
                    self.assertEqual(asks._pan_is_expired(), expired, (user_tz, tz))

    def test_expired_request(self):
        request = self.send(self.signer_a, valid_until="2099-01-01")
        request.write({"pan_valid_until": "2020-01-01", "user_id": self.ann.id})
        with self.assertRaises(UserError):
            request.signer_ids.action_sign({})
        mails = self.env["mail.mail"].search_count([])
        self.env["sign.oca.request"]._cron_pan_sign_reminders()
        self.assertEqual(request.state, "3_cancel")
        # The signer hears nothing, the sender does.
        new = self.env["mail.mail"].search([], limit=1, order="id desc")
        self.assertEqual(self.env["mail.mail"].search_count([]), mails + 1)
        self.assertIn("Expired", new.subject)
        self.assertEqual(new.recipient_ids, request.user_id.partner_id)

    def test_document_without_a_record(self):
        Wizard = self.env["pan.sign.send"].with_user(self.ann)
        wizard = Wizard.with_context(pan_sign_no_record=True).create(
            {
                "name": "Letter",
                "upload": base64.b64encode(self.pdf),
                "signer_ids": [(0, 0, {"partner_id": self.signer_a.id})],
                "placement": "manual",
            }
        )
        self.assertEqual(wizard.source, "upload")
        request = self.env["sign.oca.request"].browse(wizard.action_send()["res_id"])
        self.assertEqual((request.state, request.record_ref), ("1_draft", None))
        self.assertFalse(request.signatory_data)
        with self.assertRaises(ValidationError):
            request.with_user(self.ann).action_send()
        field = self.env.ref("sign_oca.sign_field_signature")
        item = request.with_user(self.ann).add_item({"field_id": field.id})
        self.assertTrue(item["required"])
        request.with_user(self.ann).action_send()
        self.assertEqual(request.state, "0_sent")


@tagged("post_install", "-at_install")
class TestDownload(PanSignCase, HttpCase):
    def test_download_by_number(self):
        """A request's PDF is not for whoever guesses its number."""
        request = self.send(self.signer_a)
        url = f"/my/sign/{request.id}/download"
        for login, partner, status in (
            ("sign_other", False, 404),
            ("sign_signer", self.signer_a, 200),
        ):
            values = {"partner_id": partner.id} if partner else {}
            new_test_user(self.env, login, "base.group_portal", **values)
            self.authenticate(login, login)
            self.assertEqual(self.url_open(url).status_code, status, login)
        new_test_user(self.env, "sign_all", "sign_oca.sign_oca_group_manager")
        self.authenticate("sign_all", "sign_all")
        self.assertEqual(self.url_open(url).status_code, 200)
