import json

from odoo import api, fields, models
from odoo.addons.pan_sign.models import pdf_pages
from odoo.tools.misc import formatLang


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
        # Other fields here make another digest of every quotation that is out for
        # signature: add the list as it was to _pan_sign_digests_before.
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
            # Invoicing a down payment adds lines that change nothing for the customer.
            order.order_line.filtered(lambda line: not line.is_downpayment)._pan_says(),
        ]
        return pdf_pages.sha256(json.dumps(says).encode())

    def _pan_sign_digests_before(self):
        """What earlier versions kept of the quotation as it is now."""
        self.ensure_one()
        order = self.sudo()
        # 19.0.1.1.0 had the lines of down payments as well.
        for lines in (
            order.order_line,
            order.order_line.filtered(lambda line: not line.is_downpayment),
        ):
            says = [
                order.partner_id.id,
                order.currency_id.id,
                order.payment_term_id.id,
                str(order.validity_date or ""),
                str(order.note or ""),
                lines._pan_says(),
            ]
            yield pdf_pages.sha256(json.dumps(says).encode())

    def _pan_sign_changed(self, digest):
        """A request is compared with the fields its own version kept."""
        return (
            super()._pan_sign_changed(digest)
            and digest not in self._pan_sign_digests_before()
        )

    def _pan_sign_changed_text(self):
        return self.env._("This quotation changed. Ask for a new one.")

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
                and order._pan_sign_changed(last.pan_record_digest)
            )

    def _action_confirm(self):
        result = super()._action_confirm()
        for order in self:
            signed = order.sudo()._pan_sign_requests().sorted("id")
            signed = signed.filtered(lambda r: r.state == "2_signed")[-1:]
            if signed and order._pan_sign_changed(signed.pan_record_digest):
                order._pan_sign_note_earlier()
        return result

    def _pan_sign_note_earlier(self):
        self.ensure_one()
        digits = self.currency_id.decimal_places
        self.sudo().message_post(
            body=self.env._(
                "Confirmed at %(total)s. The signed document is of an earlier version.",
                total=formatLang(self.env, self.amount_total, digits=digits),
            ),
            subtype_xmlid="mail.mt_note",
            author_id=self.env.ref("base.partner_root").id,
        )

    def _action_cancel(self):
        result = super()._action_cancel()
        for order in self:
            order._pan_sign_cancel_open(
                self.env._("%(record)s was cancelled.", record=order.display_name)
            )
        return result


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    def _pan_says(self):
        return [
            [
                line.display_type or "",
                line.name or "",
                line.product_uom_qty,
                line.product_uom_id.id,
                line.price_unit,
                line.discount,
                sorted(line.tax_ids.ids),
            ]
            for line in self.sorted()
        ]
