from unittest.mock import patch

from odoo.addons.pan_sign.tests.common import sample_pdf
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestSaleSign(TransactionCase):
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

    def send(self):
        action = self.order.action_pan_sign_send()
        wizard = self.env["pan.sign.send"].with_context(**action["context"]).create({})
        with patch.object(
            type(wizard), "_pan_render_report", return_value=sample_pdf()
        ):
            wizard.action_send()
        return self.order._pan_sign_requests().sorted("id")[-1]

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
