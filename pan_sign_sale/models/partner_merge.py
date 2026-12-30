from odoo import models


class BasePartnerMergeAutomaticWizard(models.TransientModel):
    _inherit = "base.partner.merge.automatic.wizard"

    def _merge(self, partner_ids, dst_partner=None, extra_checks=True):
        """The same customer under another number is no other quotation."""
        orders = self.env["sale.order"].sudo().with_context(active_test=False)
        same = []
        for order in orders.search(
            [
                "|",
                "|",
                ("partner_id", "in", partner_ids),
                ("partner_invoice_id", "in", partner_ids),
                ("partner_shipping_id", "in", partner_ids),
            ]
        ):
            kept = order._pan_sign_requests().filtered("pan_record_digest")
            same += [
                (order, request)
                for request in kept
                if not order._pan_sign_changed(request.pan_record_digest)
            ]
        result = super()._merge(
            partner_ids, dst_partner=dst_partner, extra_checks=extra_checks
        )
        self.env.invalidate_all()
        for order, request in same:
            request.pan_record_digest = order._pan_sign_digest()
        return result
