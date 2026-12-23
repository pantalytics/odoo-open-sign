import base64
from datetime import timedelta
from unittest.mock import patch

from odoo import fields, http
from odoo.addons.pan_sign.tests.common import sample_pdf
from odoo.tests import HttpCase, TransactionCase, tagged


class SaleSignCase:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.email = "sender@example.com"
        cls.customer = cls.env["res.partner"].create(
            {"name": "Quote Customer", "email": "customer@example.com"}
        )
        product = cls.env["product.product"].create(
            {"name": "Consulting", "list_price": 100}
        )
        cls.order = cls.env["sale.order"].create(
            {
                "partner_id": cls.customer.id,
                "order_line": [(0, 0, {"product_id": product.id})],
            }
        )

    def send(self, **values):
        action = self.order.action_pan_sign_send()
        wizard = self.env["pan.sign.send"].with_context(**action["context"])
        wizard = wizard.create(values)
        with patch.object(
            type(wizard), "_pan_render_report", return_value=sample_pdf()
        ):
            wizard.action_send()
        return self.order._pan_sign_requests().sorted("id")[-1]

    def outdated(self):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.order.pan_sign_outdated


@tagged("post_install", "-at_install")
class TestSaleSign(SaleSignCase, TransactionCase):
    def test_send_quotation_for_signature(self):
        action = self.order.action_pan_sign_send()
        wizard = self.env["pan.sign.send"].with_context(**action["context"]).create({})
        self.assertEqual(wizard.report_id, self.env.ref("sale.action_report_saleorder"))
        self.assertEqual(wizard.source, "report")
        self.assertEqual(wizard.signer_ids.partner_id, self.customer)
        self.assertEqual(wizard.name, self.order.display_name)
        # Tests render reports as HTML; the PDF itself is wkhtmltopdf's job.
        with patch.object(
            type(wizard), "_pan_render_report", return_value=sample_pdf()
        ):
            wizard.action_send()
        self.assertEqual(self.order.pan_sign_request_count, 1)
        request = self.order._pan_sign_requests()
        self.assertEqual(request.record_ref, self.order)
        self.assertEqual(request.state, "0_sent")
        invite = self.env["mail.message"].search(
            [
                ("model", "=", "sale.order"),
                ("res_id", "=", self.order.id),
                ("partner_ids", "in", self.customer.ids),
            ]
        )
        self.assertEqual(len(invite), 1)
        view = self.order.action_pan_sign_view()
        self.assertEqual(view["res_id"], request.id)

    def test_a_quotation_that_changed(self):
        first = self.send()
        self.assertFalse(self.order.pan_sign_outdated)
        self.order.order_line.price_unit = 250
        self.order.invalidate_recordset(["pan_sign_outdated"])
        self.assertTrue(self.order.pan_sign_outdated)
        second = self.send()
        self.order.invalidate_recordset(["pan_sign_outdated"])
        self.assertFalse(self.order.pan_sign_outdated)
        self.assertEqual(first.state, "3_cancel", "the old price can still be signed")
        self.assertEqual(second.state, "0_sent")

    def test_a_cancelled_quotation_is_not_signed(self):
        request = self.send()
        self.order.action_cancel()
        self.assertEqual(request.state, "3_cancel")

    def test_a_deleted_quotation_is_not_signed(self):
        request = self.send()
        self.order.unlink()
        self.assertEqual(request.state, "3_cancel")

    def test_a_colleague_sends_it_again(self):
        """One quotation, one price to sign, whoever sent the first."""
        first = self.send()
        colleague = self.env["res.users"].create(
            {
                "name": "Colleague",
                "login": "sign_colleague",
                "email": "colleague@example.com",
                "group_ids": [
                    (4, self.env.ref("sales_team.group_sale_salesman_all_leads").id),
                    (4, self.env.ref("sign_oca.sign_oca_group_user").id),
                ],
            }
        )
        order = self.order.with_user(colleague)
        action = order.action_pan_sign_send()
        wizard = (
            self.env["pan.sign.send"]
            .with_user(colleague)
            .with_context(**action["context"])
            .create({})
        )
        self.assertTrue(wizard.has_open and wizard.cancel_open)
        with patch.object(
            type(wizard), "_pan_render_report", return_value=sample_pdf()
        ):
            wizard.action_send()
        self.assertEqual(first.state, "3_cancel")

    def test_what_is_printed_and_changed(self):
        tax = self.env["account.tax"].create({"name": "T", "amount": 10})
        self.order.order_line.tax_ids = tax
        other = self.env["res.partner"].create({"name": "Other address"})
        self.send()
        self.assertFalse(self.outdated())
        tax.amount = 21
        self.order.action_update_taxes()
        self.order.order_line.tax_ids = tax
        self.assertTrue(self.outdated(), "the total is another one")
        for field, value in (
            ("partner_shipping_id", other.id),
            ("partner_invoice_id", other.id),
            ("client_order_ref", "PO 7"),
            ("commitment_date", "2027-03-01 10:00:00"),
        ):
            with self.subTest(field=field):
                self.send()
                self.assertFalse(self.outdated())
                self.order[field] = value
                self.assertTrue(self.outdated())

    def test_another_document_leaves_the_quotation_open(self):
        quote = self.send()
        other = self.send(
            source="upload", upload=base64.b64encode(sample_pdf()), name="Terms"
        )
        self.assertEqual(quote.state, "0_sent")
        again = self.send()
        self.assertEqual(quote.state, "3_cancel")
        self.assertEqual(other.state, "0_sent", "printing again replaces the print")
        self.assertEqual(again.state, "0_sent")

    def test_placing_fields_cancels_the_earlier_one_when_it_is_sent(self):
        first = self.send()
        second = self.send(placement="manual")
        self.assertEqual(second.state, "1_draft")
        self.assertEqual(first.state, "0_sent", "nothing took its place yet")
        second.add_item(
            {
                "field_id": self.env.ref("sign_oca.sign_field_signature").id,
                "page": 1,
                "position_x": 10,
                "position_y": 10,
                "width": 30,
                "height": 10,
            }
        )
        second.action_send()
        self.assertEqual(second.state, "0_sent")
        self.assertEqual(first.state, "3_cancel")

    def test_a_confirmed_quotation_gets_no_reminders(self):
        request = self.send()
        late = fields.Datetime.now() - timedelta(days=4)
        request.pan_last_sent = late
        self.order.action_confirm()
        cron = self.env["sign.oca.request"]._cron_pan_sign_reminders
        cron()
        self.assertEqual(request.pan_reminder_count, 0)
        self.assertEqual(request.state, "0_sent")
        self.assertTrue(request.signer_ids._pan_is_open())
        self.order._action_cancel()
        other = self.order.copy()
        self.order = other
        request = self.send()
        request.pan_last_sent = late
        cron()
        self.assertEqual(request.pan_reminder_count, 1)


@tagged("post_install", "-at_install")
class TestSalePortal(SaleSignCase, HttpCase):
    def test_the_customer_declines_in_the_portal(self):
        self.order.require_signature = True
        request = self.send()
        token = self.order._portal_ensure_token()
        self.authenticate(None, None)
        self.url_open(
            f"/my/orders/{self.order.id}/decline?access_token={token}",
            data={
                "decline_message": "Too much",
                "csrf_token": http.Request.csrf_token(self),
            },
        )
        self.assertEqual(self.order.state, "cancel")
        self.assertEqual(request.state, "3_cancel")
        log = self.env["sign.oca.request.log"].search(
            [("request_id", "=", request.id), ("action", "=", "cancel")]
        )
        self.assertEqual(log.partner_id, self.customer)
        self.assertEqual(log.uid, self.env.ref("base.public_user"))
        said = request.message_ids.filtered(lambda m: "was cancelled" in m.body)
        self.assertEqual(said.author_id, self.customer)

    def test_the_customer_switches_an_option_on(self):
        if "is_optional" not in self.env["sale.order.line"]._fields:
            self.skipTest("Options are of Quotation Builder")
        self.order.write(
            {
                "order_line": [
                    (
                        0,
                        0,
                        {
                            "display_type": "line_section",
                            "name": "Options",
                            "is_optional": True,
                            "sequence": 90,
                        },
                    ),
                    (
                        0,
                        0,
                        {
                            "product_id": self.order.order_line.product_id.id,
                            "product_uom_qty": 0,
                            "sequence": 91,
                        },
                    ),
                ]
            }
        )
        option = self.order.order_line.sorted("sequence")[-1]
        request = self.send()
        total = self.order.amount_total
        self.assertFalse(self.outdated())
        self.make_jsonrpc_request(
            f"/my/orders/{self.order.id}/update_line_dict",
            {
                "line_id": option.id,
                "access_token": self.order._portal_ensure_token(),
                "input_quantity": 2,
            },
        )
        self.env.invalidate_all()
        self.assertGreater(self.order.amount_total, total)
        self.assertTrue(self.outdated())
        self.assertEqual(request.state, "0_sent")
