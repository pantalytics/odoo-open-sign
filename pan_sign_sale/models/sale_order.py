import json

from odoo import api, fields, models
from odoo.addons.pan_sign.models import pdf_pages


class SaleOrder(models.Model):
    _name = "sale.order"
    _inherit = ["sale.order", "pan.sign.mixin"]

    pan_sign_outdated = fields.Boolean(compute="_compute_pan_sign_outdated")

    def _pan_sign_default_report(self):
        quotation = self.env.ref(
            "sale.action_report_saleorder", raise_if_not_found=False
        )
        return quotation or super()._pan_sign_default_report()

    def _pan_sign_replaces_open(self):
        return True

    def _pan_sign_reminds(self):
        """The customer agreed already, in the portal or to whoever confirmed it."""
        return self.state != "sale"

    def _pan_sign_digest(self):
        """What the customer agrees to: who, what, how much and until when."""
        self.ensure_one()
        order = self.sudo()
        says = [
            order.partner_id.id,
            order.partner_invoice_id.id,
            order.partner_shipping_id.id,
            order.client_order_ref or "",
            str(order.commitment_date or ""),
            order.currency_id.id,
            order.currency_id.round(order.amount_untaxed),
            order.currency_id.round(order.amount_total),
            order.payment_term_id.id,
            str(order.validity_date or ""),
            str(order.note or ""),
            [
                [
                    line.display_type or "",
                    line.name or "",
                    line.product_uom_qty,
                    line.product_uom_id.id,
                    line.price_unit,
                    line.discount,
                    sorted(line.tax_ids.ids),
                ]
                # Invoicing a down payment adds lines that change nothing for the customer.
                for line in order.order_line.sorted()
                if not line.is_downpayment
            ],
        ]
        return pdf_pages.sha256(json.dumps(says).encode())

    @api.depends("state", "order_line", "amount_total")
    def _compute_pan_sign_outdated(self):
        """The customer has, or signed, another quotation than this one."""
        for order in self:
            last = order.sudo()._pan_sign_requests() if order.id else order.browse()
            last = last.filtered(
                lambda r: r.pan_record_digest and r.state in ("0_sent", "2_signed")
            ).sorted("id")[-1:]
            order.pan_sign_outdated = bool(
                last
                and (last.state == "0_sent" or order.state in ("draft", "sent"))
                and order.state != "cancel"
                and last.pan_record_digest != order._pan_sign_digest()
            )

    def _action_cancel(self):
        result = super()._action_cancel()
        for order in self:
            order._pan_sign_cancel_open(
                self.env._("%(record)s was cancelled.", record=order.display_name)
            )
        return result
