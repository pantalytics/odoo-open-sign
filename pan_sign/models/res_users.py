from odoo import fields, models
from odoo.orm.models import NO_ACCESS

# Not even through the files Odoo keeps them in.
PICTURES = ("pan_sign_signature", "pan_sign_initials")


class ResUsers(models.Model):
    _inherit = "res.users"

    # Nobody reads these, not the user either: only the page where they sign gets them.
    pan_sign_signature = fields.Binary(
        string="Signature", attachment=True, copy=False, groups=NO_ACCESS
    )
    pan_sign_initials = fields.Binary(
        string="Initials", attachment=True, copy=False, groups=NO_ACCESS
    )
