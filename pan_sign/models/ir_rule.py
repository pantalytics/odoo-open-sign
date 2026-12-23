from odoo import api, models

# The rules of sign_oca that security/pan_sign_security.xml gives another domain.
OURS = (
    "sign_oca_request_rule_user_read",
    "sign_oca_request_signer_rule_user_read",
    "sign_oca_request_signer_rule_base_user_read",
)
MODELS = ("sign.oca.request", "sign.oca.request.signer", "sign.oca.request.log")


class IrRule(models.Model):
    _inherit = "ir.rule"

    @api.model
    def _pan_sign_only_ours(self):
        """Who sees and changes a request is decided by our rules alone.

        The rules of a person's groups add up. A rule that sign_oca brings for its
        users, or for everybody who works here, would open more than ours do.
        Those for managers and per company stay.
        """
        data = self.env["ir.model.data"].search(
            [("module", "=", "sign_oca"), ("model", "=", "ir.rule")]
        )
        rules = self.browse(
            data.filtered(lambda d: d.name not in OURS).mapped("res_id")
        )
        everybody = self.env.ref("base.group_user") | self.env.ref(
            "sign_oca.sign_oca_group_user"
        )
        rules.filtered(
            lambda r: r.model_id.model in MODELS and r.groups & everybody
        ).domain_force = "[(0, '=', 1)]"
