from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.mail_address import mail_address


class PanSignReplace(models.TransientModel):
    _name = "pan.sign.replace"
    _description = "Replace a signer"

    signer_id = fields.Many2one(
        "sign.oca.request.signer",
        string="Instead of",
        required=True,
        ondelete="cascade",
    )
    partner_id = fields.Many2one(
        "res.partner",
        string="Signer",
        required=True,
        compute="_compute_partner_id",
        store=True,
        readonly=False,
    )
    email = fields.Char(compute="_compute_email", store=True, readonly=False)
    has_other_email = fields.Boolean(compute="_compute_has_other_email")
    change_email = fields.Boolean("Change Email of Contact")

    @api.depends("signer_id")
    def _compute_partner_id(self):
        for wizard in self:
            wizard.partner_id = wizard.signer_id.partner_id

    @api.depends("partner_id")
    def _compute_email(self):
        for wizard in self:
            wizard.email = wizard.partner_id.email

    @api.depends("partner_id", "email")
    def _compute_has_other_email(self):
        for wizard in self:
            has, new = wizard.partner_id.email, (wizard.email or "").strip()
            wizard.has_other_email = bool(has and new and new != has)

    def action_replace(self):
        self.ensure_one()
        self.signer_id._pan_check_replaceable()
        _ = self.env._
        email = (self.email or "").strip()
        if not mail_address(email):
            raise UserError(_("%s is not an email address.", email or "-"))
        if self.has_other_email and not self.change_email:
            raise UserError(
                _(
                    "The address of %(signer)s is %(address)s.",
                    signer=self.partner_id.display_name,
                    address=self.partner_id.email,
                )
            )
        if email != (self.partner_id.email or ""):
            # The address is the contact's, for whoever may change that contact.
            self.partner_id.email = email
        self.signer_id._pan_replace(self.partner_id)
        return {"type": "ir.actions.act_window_close"}
