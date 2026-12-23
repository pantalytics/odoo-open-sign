import re
from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from .common import PanSignCase, SignerCase, sample_pdf, signature_png


@tagged("post_install", "-at_install")
class TestOrder(PanSignCase, TransactionCase):
    def invited(self, partner):
        return self.env["mail.message"].search_count(
            [("partner_ids", "in", partner.ids), ("subject", "like", "sign")]
        )

    def test_reminders_go_to_whose_turn_it_is(self):
        request = self.send(self.signer_a | self.signer_b, in_order=True)
        self.assertTrue(self.invited(self.signer_a))
        self.assertFalse(self.invited(self.signer_b))
        request.pan_last_sent = fields.Datetime.now() - timedelta(days=4)
        self.env["sign.oca.request"]._cron_pan_sign_reminders()
        self.assertEqual(self.invited(self.signer_a), 2)
        self.assertFalse(self.invited(self.signer_b))

    def test_the_order_is_fixed_once_sent(self):
        request = self.send(self.signer_a | self.signer_b, in_order=True)
        admin = self.env.ref("base.user_admin")
        with self.assertRaises(UserError):
            request.with_user(admin).pan_in_order = False
        with self.assertRaises(UserError):
            request.with_user(admin).signer_ids[0].pan_sequence = 9

    def test_everyone_at_once_is_the_default(self):
        self.send(self.signer_a | self.signer_b)
        self.assertTrue(self.invited(self.signer_a))
        self.assertTrue(self.invited(self.signer_b))

    def test_an_order_on_a_template(self):
        role = self.env["sign.oca.role"].create({"name": "One"})
        other = self.env["sign.oca.role"].create({"name": "Two"})
        signature = self.env["sign.oca.field"].search(
            [("field_type", "=", "signature")], limit=1
        )
        template = self.env["sign.oca.template"].create(
            {
                "name": "Lease",
                "data": self.pdf_attachment.datas,
                "pan_in_order": True,
                "item_ids": [
                    fields.Command.create(
                        {
                            "role_id": r.id,
                            "field_id": signature.id,
                            "page": 1,
                            "position_x": 10,
                            "position_y": 10 + 20 * i,
                            "width": 20,
                            "height": 5,
                        }
                    )
                    for i, r in enumerate((role, other))
                ],
            }
        )
        wizard = (
            self.env["sign.oca.template.generate"]
            .with_context(default_template_id=template.id)
            .create(
                {
                    "signer_ids": [
                        fields.Command.clear(),
                        fields.Command.create(
                            {
                                "role_id": role.id,
                                "partner_id": self.signer_a.id,
                                "pan_sequence": 2,
                            }
                        ),
                        fields.Command.create(
                            {
                                "role_id": other.id,
                                "partner_id": self.signer_b.id,
                                "pan_sequence": 1,
                            }
                        ),
                    ]
                }
            )
        )
        self.assertTrue(wizard.pan_in_order)
        wizard.generate()
        self.assertTrue(self.invited(self.signer_b))
        self.assertFalse(self.invited(self.signer_a))

    def test_days_are_those_of_the_people(self):
        request = self.send(self.signer_a)
        signer = request.signer_ids.sudo()
        request.sudo().user_id.tz = "Pacific/Auckland"
        # 13 hours ahead: the 11th there, while it is the 10th in UTC.
        with freeze_time("2027-01-10 12:00:00"):
            self.assertIn("11", signer._pan_today())
            signer.partner_id.tz = "America/New_York"
            self.assertIn("10", signer._pan_today())
            request.pan_valid_until = "2027-01-10"
            self.assertTrue(request._pan_is_expired())
            request.pan_valid_until = "2027-01-11"
            self.assertFalse(request._pan_is_expired())

    def test_an_earlier_request_is_cancelled_only_when_asked(self):
        first = self.send(self.signer_a)
        second = self.send(self.signer_a)
        self.assertEqual(first.state, "0_sent")
        report = self.env["ir.actions.report"].search([], limit=1)
        printed = {"source": "report", "report_id": report.id, "cancel_open": True}
        with patch.object(
            type(self.env["pan.sign.send"]),
            "_pan_render_report",
            return_value=sample_pdf(),
        ):
            third = self.send(self.signer_a, **dict(printed, cancel_open=False))
            fourth = self.send(self.signer_a, **dict(printed, cancel_open=False))
            self.assertEqual(third.state, "0_sent")
            # Another document about the same record does not take its place.
            self.send(self.signer_a, cancel_open=True)
            self.assertEqual(third.state, "0_sent")
            self.send(self.signer_a, **printed)
        self.assertEqual((third | fourth).mapped("state"), ["3_cancel"] * 2)
        self.assertEqual((first | second).mapped("state"), ["0_sent"] * 2)

    def test_an_archived_contact_is_not_silently_skipped(self):
        """Odoo mails nobody who is archived, and says nothing."""
        self.signer_a.active = False
        with self.assertRaises(UserError):
            self.send(self.signer_a)
        self.signer_a.active = True
        request = self.send(self.signer_a)
        self.signer_a.active = False
        asked = self.invited(self.signer_a)
        request._pan_remind()
        self.assertEqual(self.invited(self.signer_a), asked)
        told = self.env["mail.message"].search(
            [("subject", "like", "Not asked to sign")], limit=1
        )
        self.assertEqual(told.partner_ids, request.user_id.partner_id)


@tagged("post_install", "-at_install")
class TestOrderHttp(SignerCase, HttpCase):
    def test_one_after_the_other(self):
        request = self.send(self.signer_a | self.signer_b, in_order=True)
        first, second = request.signer_ids.sorted("pan_sequence")
        page = f"/sign_oca/document/{second.id}/{second._portal_ensure_token()}"
        self.assertIn("not your turn yet", self.url_open(page).text)
        content = self.url_open(page.replace("/document/", "/content/"))
        self.assertEqual(content.status_code, 404)
        values = {"signature": signature_png(), "text": "Bob"}
        filled = {
            key: dict(item, value=values.get(item["field_type"]))
            for key, item in request.signatory_data.items()
        }
        with self.assertRaisesRegex(UserError, "not your turn yet"):
            second.action_sign(filled, access_token=second.access_token)
        self.sign(first)
        self.assertEqual(request.state, "0_sent")
        self.assertEqual(second.pan_email, "bob@example.com")
        self.sign(second)
        self.assertEqual(request.state, "2_signed")

    def test_the_next_one_is_archived_by_then(self):
        request = self.send(self.signer_a | self.signer_b, in_order=True)
        self.signer_b.active = False
        self.sign(request.signer_ids.sorted("pan_sequence")[0])
        self.assertTrue(request.signer_ids.sorted("pan_sequence")[0].signed_on)
        told = self.env["mail.message"].search(
            [("subject", "=", "Not asked to sign: Bob Signer")]
        )
        self.assertEqual(told.partner_ids, request.user_id.partner_id)

    def test_signing_again_shows_what_was_signed(self):
        request = self.send(self.signer_a | self.signer_b)
        signer = request.signer_ids[0]
        self.sign(signer)
        done = signer.signed_on
        again = self.rpc(f"/sign_oca/sign/{signer.id}/{signer.access_token}", items={})
        self.assertEqual(again["type"], "ir.actions.act_url")
        self.assertEqual(signer.signed_on, done)

    def test_one_person_signs_for_two(self):
        request = self.send([self.signer_a, self.signer_a])
        first, second = request.signer_ids
        self.assertNotEqual(first.access_token, second.access_token)
        self.sign(first)
        self.assertEqual(request.state, "0_sent")
        self.sign(second)
        self.assertEqual(request.state, "2_signed")

    def test_a_document_name_is_text(self):
        name = "<b>Lease</b> 契約 عقد 🙂 " + "x" * 500
        request = self.send(self.signer_a, name=name)
        signer = request.signer_ids
        page = f"/sign_oca/document/{signer.id}/{signer._portal_ensure_token()}"
        self.assertNotIn("<b>Lease", self.url_open(page).text)
        self.sign(signer)
        self.assertNotIn("<b>Lease", self.url_open(page).text)
        signed = self.url_open(f"/pan_sign/signed/{signer.id}/{signer.access_token}")
        self.assertEqual(signed.content[:5], b"%PDF-")

    def test_a_portal_user_before_and_after_their_turn(self):
        new_test_user(
            self.env, "sign_bob", "base.group_portal", partner_id=self.signer_b.id
        )
        request = self.send(self.signer_a | self.signer_b, in_order=True)
        first, second = request.signer_ids.sorted("pan_sequence")
        self.authenticate("sign_bob", "sign_bob")
        download = f"/my/sign/{request.id}/download"
        self.assertEqual(self.url_open(download).status_code, 404)
        listed = self.url_open("/my/sign_requests").text
        links = re.findall(rf"/sign_oca/document/{second.id}/([^\"?]+)", listed)
        self.assertEqual(links, [second.access_token])
        page = f"/sign_oca/document/{second.id}/{links[0]}"
        self.assertIn("not your turn yet", self.url_open(page).text)
        self.sign(first)
        self.assertEqual(second.access_token, links[0], "the page they have open")
        self.assertEqual(self.url_open(download).status_code, 200)
        request.pan_valid_until = "2020-01-31"
        self.assertEqual(self.url_open(download).status_code, 404)
        request.pan_valid_until = False
        self.sign(second)
        self.assertEqual(self.url_open(download).status_code, 200)

    def test_only_who_was_asked_is_named(self):
        self.send(self.signer_a | self.signer_b, in_order=True)
        note = self.env["mail.message"].search(
            [
                ("model", "=", "res.partner"),
                ("res_id", "=", self.record.id),
                ("body", "like", "for signature to"),
            ],
            limit=1,
        )
        self.assertIn("Ann Signer", note.body)
        self.assertNotIn("Bob Signer", note.body)

    def test_the_next_invitation_is_not_from_the_one_before(self):
        request = self.send(self.signer_a | self.signer_b, in_order=True)
        first, second = request.signer_ids.sorted("pan_sequence")
        self.sign(first)
        logs = self.env["sign.oca.request.log"].search(
            [("request_id", "=", request.id)]
        )
        signed = logs.filtered(lambda log: log.action == "sign")
        self.assertEqual(signed.ip, "127.0.0.1")
        asked = logs.filtered(
            lambda log: log.action == "pan_sent" and log.signer_id == second
        )
        self.assertEqual(asked.ip, "0.0.0.0")
        self.assertFalse(asked.pan_user_agent)
