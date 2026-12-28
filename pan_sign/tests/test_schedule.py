from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from .common import TemplateCase


@tagged("post_install", "-at_install")
class TestSchedule(TemplateCase, TransactionCase):
    def setUp(self):
        super().setUp()
        self.moment = fields.Datetime.now().replace(microsecond=0) + timedelta(days=2)
        self.request = self.draft()

    def run_cron(self, moment=None):
        with freeze_time((moment or self.moment) + timedelta(minutes=1)):
            self.env["sign.oca.request"]._cron_pan_sign_scheduled()

    def test_it_leaves_at_its_moment(self):
        self.request._pan_schedule(self.moment)
        self.assertEqual(self.request.state, "1_draft")
        self.assertFalse(self.mails_to(self.signer_a))
        self.env["sign.oca.request"]._cron_pan_sign_scheduled()
        self.assertEqual(self.request.state, "1_draft")
        self.run_cron()
        self.assertEqual(self.request.state, "0_sent")
        self.assertFalse(self.request.pan_scheduled_on)
        self.assertEqual(len(self.mails_to(self.signer_a)), 1)
        self.assertEqual(
            self.actions(self.request), ["pan_scheduled", "validate", "pan_sent"]
        )
        self.run_cron()
        self.assertEqual(len(self.mails_to(self.signer_a)), 1)

    def test_it_wakes_the_cron(self):
        self.request._pan_schedule(self.moment)
        cron = self.env.ref("pan_sign.ir_cron_sign_scheduled")
        trigger = self.env["ir.cron.trigger"].search(
            [("cron_id", "=", cron.id), ("call_at", "=", self.moment)]
        )
        self.assertTrue(trigger)

    def test_nobody_changes_it_meanwhile(self):
        self.request._pan_schedule(self.moment)
        for vals in (
            {"name": "Other"},
            {"pan_message": "<p>Other</p>"},
            {"pan_cc_ids": [(4, self.signer_b.id)]},
            {"signer_ids": [(0, 0, {"partner_id": self.signer_b.id})]},
            {"user_id": self.bob.id},
        ):
            for user in (self.ann, self.env.ref("base.user_admin")):
                with self.subTest(vals=vals), self.assertRaises(UserError):
                    self.request.with_user(user).write(vals)
        with self.assertRaises(UserError):
            self.request.signer_ids.partner_id = self.signer_b
        with self.assertRaises(AccessError):
            self.request.pan_scheduled_on = False
        self.request.action_pan_cancel_schedule()
        self.request.name = "Other"
        self.run_cron()
        self.assertEqual(self.request.state, "1_draft")
        self.assertIn("pan_unscheduled", self.actions(self.request))

    def test_send_now(self):
        self.request._pan_schedule(self.moment)
        self.request.action_send()
        self.assertEqual(self.request.state, "0_sent")
        self.run_cron()
        self.assertEqual(len(self.mails_to(self.signer_a)), 1)

    def test_what_is_wrong_is_told(self):
        self.request._pan_schedule(self.moment)
        self.signer_a.email = False
        self.run_cron()
        self.assertEqual(self.request.state, "1_draft")
        self.assertFalse(self.request.pan_scheduled_on)
        told = self.mails_to(self.ann.partner_id)[-1:]
        self.assertIn("Not sent", told.subject)
        self.assertIn("no email address", told.body)
        self.assertEqual(self.actions(self.request)[-1], "pan_not_sent")

    def test_the_rights_are_those_of_then(self):
        self.record.company_id = self.env.company
        self.request.record_ref = f"res.partner,{self.record.id}"
        self.request._pan_schedule(self.moment)
        self.env["ir.rule"].create(
            {
                "name": "Not this one",
                "model_id": self.env["ir.model"]._get_id("res.partner"),
                "domain_force": f"[('id', '!=', {self.record.id})]",
            }
        )
        self.run_cron()
        self.assertEqual(self.request.state, "1_draft")
        self.assertEqual(self.actions(self.request)[-1], "pan_not_sent")

    def test_a_sender_without_login(self):
        self.request._pan_schedule(self.moment)
        self.ann.active = False
        self.run_cron()
        self.assertEqual(self.request.state, "1_draft")

    def test_one_that_fails_does_not_stop_the_next(self):
        other = self.draft(self.signer_b)
        self.request._pan_schedule(self.moment)
        other._pan_schedule(self.moment)
        self.signer_a.email = False
        self.run_cron()
        self.assertEqual((self.request.state, other.state), ("1_draft", "0_sent"))

    def test_moments_that_cannot_be(self):
        with self.assertRaises(UserError):
            self.request._pan_schedule(fields.Datetime.now() - timedelta(hours=1))
        self.request.pan_valid_until = fields.Date.today()
        with self.assertRaises(UserError):
            self.request._pan_schedule(self.moment)
        self.request.pan_valid_until = False
        self.request.signatory_data = {}
        with self.assertRaises(UserError):
            self.request._pan_schedule(self.moment)
        with self.assertRaises(AccessError):
            self.request.with_user(self.bob)._pan_schedule(self.moment)

    def test_switched_off(self):
        self.env.ref("pan_sign.ir_cron_sign_scheduled").active = False
        with self.assertRaises(UserError):
            self.request._pan_schedule(self.moment)

    def test_days_count_from_when_it_is_sent(self):
        self.template.pan_valid_days = 5
        wizard = (
            self.env["sign.oca.template.generate"]
            .with_user(self.ann)
            .with_context(default_template_id=self.template.id)
            .create(
                {
                    "scheduled_on": self.moment,
                    "signer_ids": [
                        (5, 0, 0),
                        (
                            0,
                            0,
                            {"role_id": self.role.id, "partner_id": self.signer_a.id},
                        ),
                    ],
                }
            )
        )
        request = self.env["sign.oca.request"].browse(wizard.generate()["res_id"])
        self.assertEqual(request.pan_scheduled_on, self.moment)
        self.assertGreaterEqual(
            request.pan_valid_until, self.moment.date() + timedelta(days=4)
        )

    def for_a_colleague(self, login="plans"):
        """A manager sets up a request in the name of somebody who reads more."""
        boss = new_test_user(
            self.env,
            login,
            "sign_oca.sign_oca_group_manager",
            email="plans@example.com",
        )
        request = self.draft(user=boss)
        request.user_id = self.ann
        return boss, request

    def test_who_scheduled_it_sends_it(self):
        boss, request = self.for_a_colleague()
        request._pan_schedule(self.moment)
        self.assertEqual(request.pan_scheduled_by, boss)
        with self.assertRaises(AccessError):
            request.pan_scheduled_by = self.ann
        self.run_cron()
        self.assertEqual(request.state, "0_sent")
        self.assertFalse(request.pan_scheduled_by)
        self.assertEqual(self.logs(request).mapped("uid"), boss)

    def test_it_reads_with_the_rights_of_both(self):
        self.signer_a.city = "Utrecht"
        field = self.env["sign.oca.field"].create(
            {
                "name": "City",
                "field_type": "text",
                "pan_link": "signer",
                "pan_path": "city",
            }
        )
        special = self.env["res.groups"].create({"name": "Reads cities"})
        xmlid = {"module": "pan_sign", "name": "test_reads_cities"}
        self.env["ir.model.data"].create(
            dict(xmlid, model="res.groups", res_id=special.id)
        )
        column = self.env["res.partner"]._fields["city"]
        for reads in ("ann", "boss", "both"):
            boss, request = self.for_a_colleague(f"plans_{reads}")
            [item] = request.pan_add_items([{"field_id": field.id}])
            boss.group_ids -= special
            self.ann.group_ids -= special
            if reads != "boss":
                self.ann.group_ids += special
            if reads != "ann":
                boss.group_ids += special
            request._pan_schedule(self.moment)
            with patch.object(column, "groups", "pan_sign.test_reads_cities"):
                self.run_cron()
            self.assertEqual(request.state, "0_sent")
            offered = request._pan_asked_items()[str(item["id"])]["pan_value"]
            self.assertEqual(offered, "Utrecht" if reads == "both" else False, reads)

    def test_who_scheduled_it_hears_that_it_failed(self):
        boss, request = self.for_a_colleague()
        request._pan_schedule(self.moment)
        self.signer_a.email = False
        self.run_cron()
        self.assertFalse(request.pan_scheduled_by)
        for user in (boss, self.ann):
            self.assertIn("Not sent", self.mails_to(user.partner_id)[-1:].subject)
