from odoo import api, fields, models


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

    @api.depends("signer_id")
    def _compute_partner_id(self):
        for wizard in self:
            wizard.partner_id = wizard.signer_id.partner_id

    @api.depends("partner_id")
    def _compute_email(self):
        for wizard in self:
            wizard.email = wizard.partner_id.email

    def action_replace(self):
        self.ensure_one()
        self.signer_id._pan_check_replaceable()
        email = (self.email or "").strip()
        if email != (self.partner_id.email or ""):
            # The address is the contact's, for whoever may change that contact.
            self.partner_id.email = email
        self.signer_id._pan_replace(self.partner_id)
        return {"type": "ir.actions.act_window_close"}
