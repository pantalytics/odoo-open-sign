from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_signature_frame = fields.Boolean(
        related="company_id.pan_signature_frame", readonly=False
    )
    pan_sign_terms = fields.Boolean(related="company_id.pan_sign_terms", readonly=False)
    pan_sign_terms_text = fields.Text(
        related="company_id.pan_sign_terms_text", readonly=False
    )
    pan_sign_terms_url = fields.Char(
        related="company_id.pan_sign_terms_url", readonly=False
    )
