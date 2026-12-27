from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    pan_signature_frame = fields.Boolean(
        string="Frame with hash",
        prefetch=False,
        help="The finished PDF shows a frame around each signature, with the start of "
        "its hash. The audit trail has the whole hash.",
    )


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_signature_frame = fields.Boolean(
        related="company_id.pan_signature_frame", readonly=False
    )
