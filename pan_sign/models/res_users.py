from odoo import fields, models
from odoo.orm.models import NO_ACCESS


class ResUsers(models.Model):
    _inherit = "res.users"

    # Nobody reads these, not the user either: only the page where they sign gets them.
    pan_sign_signature = fields.Binary(
        string="Signature", attachment=True, copy=False, groups=NO_ACCESS
    )
    pan_sign_initials = fields.Binary(
        string="Initials", attachment=True, copy=False, groups=NO_ACCESS
    )
