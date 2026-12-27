"""Code by SMS as a choice, everywhere a signer is picked. Off unless somebody picks it."""

from odoo import fields, models


def forget_in_drafts(signers):
    """On uninstall: who was asked for a code, or will be at a set time, cannot sign
    without one then. A draft is still up to its sender."""
    signers.sudo().filtered(
        lambda s: s.request_id.state == "1_draft" and not s.request_id.pan_scheduled_on
    ).write({"pan_extra_auth": False})


SMS = {"selection_add": [("sms", "Code by SMS")], "ondelete": {"sms": "set null"}}


class SignOcaRole(models.Model):
    _inherit = "sign.oca.role"

    pan_extra_auth = fields.Selection(**SMS)


class SignOcaRequestSigner(models.Model):
    _inherit = "sign.oca.request.signer"

    pan_extra_auth = fields.Selection(**SMS | {"ondelete": {"sms": forget_in_drafts}})


class PanSignSendSigner(models.TransientModel):
    _inherit = "pan.sign.send.signer"

    pan_extra_auth = fields.Selection(**SMS)


class SignOcaTemplateGenerateSigner(models.TransientModel):
    _inherit = "sign.oca.template.generate.signer"

    pan_extra_auth = fields.Selection(**SMS)
