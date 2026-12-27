from odoo import api, fields, models

from .sign_oca_request_send import check_https


class ResCompany(models.Model):
    _inherit = "res.company"

    pan_signature_frame = fields.Boolean(
        string="Frame with hash",
        prefetch=False,
        help="The finished PDF shows a frame around each signature, with the start of "
        "its hash. The audit trail has the whole hash.",
    )
    pan_sign_terms = fields.Boolean(
        string="Terms and conditions in the invitation",
        prefetch=False,
        help="A line below the invitation to sign.",
    )
    pan_sign_terms_text = fields.Text(
        string="Terms and conditions to sign", translate=True, prefetch=False
    )
    pan_sign_terms_url = fields.Char(
        string="Link to the terms and conditions to sign", prefetch=False
    )

    @api.constrains("pan_sign_terms_url")
    def _check_pan_sign_terms_url(self):
        for company in self:
            check_https(self.env, company.pan_sign_terms_url)
