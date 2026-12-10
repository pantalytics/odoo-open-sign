from odoo import models


class SaleOrder(models.Model):
    _name = "sale.order"
    _inherit = ["sale.order", "pan.sign.mixin"]

    def _pan_sign_default_report(self):
        return self.env.ref("sale.action_report_saleorder")
