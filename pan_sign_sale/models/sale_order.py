from odoo import models


class SaleOrder(models.Model):
    _name = "sale.order"
    _inherit = ["sale.order", "pan.sign.mixin"]

    def _pan_sign_default_report(self):
        quotation = self.env.ref(
            "sale.action_report_saleorder", raise_if_not_found=False
        )
        return quotation or super()._pan_sign_default_report()
