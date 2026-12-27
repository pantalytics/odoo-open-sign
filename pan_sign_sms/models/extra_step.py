"""Code by SMS as a choice, everywhere a signer is picked. Off unless somebody picks it."""

from odoo import fields, models
from odoo.addons.pan_sign.models.sign_oca_request_log import keep

# On uninstall the value stays: who had to show a code cannot sign without one then.
SMS = {"selection_add": [("sms", "Code by SMS")], "ondelete": {"sms": keep}}


class SignOcaRole(models.Model):
    _inherit = "sign.oca.role"

    pan_extra_auth = fields.Selection(**SMS)


class SignOcaRequestSigner(models.Model):
    _inherit = "sign.oca.request.signer"

    pan_extra_auth = fields.Selection(**SMS)


class PanSignSendSigner(models.TransientModel):
    _inherit = "pan.sign.send.signer"

    pan_extra_auth = fields.Selection(**SMS)


class SignOcaTemplateGenerateSigner(models.TransientModel):
    _inherit = "sign.oca.template.generate.signer"

    pan_extra_auth = fields.Selection(**SMS)
