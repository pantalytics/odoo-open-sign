from odoo import api, fields, models
from odoo.exceptions import UserError

MAX_AT_ONCE = 200


class PanSignMany(models.TransientModel):
    """One template to many contacts: each gets a request of their own."""

    _name = "pan.sign.many"
    _inherit = "pan.sign.options"
    _description = "Send a template to many contacts"

    template_id = fields.Many2one("sign.oca.template", string="Template", required=True)
    partner_ids = fields.Many2many(
        "res.partner",
        "pan_sign_many_partner_rel",
        "wizard_id",
        "partner_id",
        string="Contacts",
    )
    role_id = fields.Many2one(
        "sign.oca.role",
        string="They sign as",
        compute="_compute_role_id",
        store=True,
        readonly=False,
        domain="[('id', 'in', role_ids)]",
    )
    role_ids = fields.Many2many("sign.oca.role", compute="_compute_role_ids")
    signer_ids = fields.One2many(
        "pan.sign.many.signer",
        "wizard_id",
        string="Other signers",
        compute="_compute_signer_ids",
        store=True,
        readonly=False,
    )
    message = fields.Html(
        sanitize=True, compute="_compute_message", store=True, readonly=False
    )

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        if self.env.context.get("active_model") == "res.partner":
            values["partner_ids"] = [(6, 0, self.env.context.get("active_ids") or [])]
        return values

    @api.depends("template_id")
    def _compute_role_ids(self):
        for wizard in self:
            wizard.role_ids = wizard.template_id.item_ids.role_id

    @api.depends("template_id")
    def _compute_role_id(self):
        for wizard in self:
            wizard.role_id = wizard.template_id.item_ids.role_id[:1]

    @api.depends("template_id", "role_id")
    def _compute_signer_ids(self):
        for wizard in self:
            others = wizard.template_id.item_ids.role_id - wizard.role_id
            wizard.signer_ids = [(5, 0, 0)] + [
                (0, 0, {"role_id": role.id, "partner_id": role.default_partner_id.id})
                for role in others
            ]

    @api.depends("template_id")
    def _compute_message(self):
        for wizard in self:
            wizard.message = wizard.template_id.pan_message

    @api.onchange("template_id")
    def _onchange_template_id(self):
        self.may_replace = self.template_id.pan_may_replace

    def _check(self):
        _ = self.env._
        partners = self.partner_ids
        if not partners:
            raise UserError(_("Pick at least one contact."))
        if len(partners) > MAX_AT_ONCE:
            raise UserError(_("At most %(max)s contacts at once.", max=MAX_AT_ONCE))
        if self.in_person:
            raise UserError(_("Signing in person is for one request at a time."))
        self.template_id.check_access("read")
        roles = self.template_id.item_ids.role_id
        if self.role_id not in roles:
            raise UserError(_("Place at least one field on the document first."))
        others = self.signer_ids
        if any(not line.partner_id for line in others) or (
            others.role_id != roles - self.role_id
            or len(others) != len(roles - self.role_id)
        ):
            raise UserError(_("Pick a contact for every signer."))
        everyone = partners | others.partner_id
        everyone.check_access("read")
        lost = everyone.filtered(lambda p: not p.email)
        if lost:
            raise UserError(
                _(
                    "These signers have no email address: %(names)s",
                    names=", ".join(lost.mapped("display_name")),
                )
            )

    def _request_vals(self, partner):
        template = self.template_id
        places = [(self.role_id, partner)]
        places += [(line.role_id, line.partner_id) for line in self.signer_ids]
        order = {role: n for n, role in enumerate(template.item_ids.role_id, 1)}
        return dict(
            template._pan_request_vals(self.scheduled_on),
            name=f"{template.name} - {partner.name or partner.email}",
            filename=template.filename or f"{template.name}.pdf",
            template_id=template.id,
            data=template.with_context(bin_size=False).data,
            signatory_data=template._get_signatory_data(),
            ask_location=template.ask_location,
            pan_message=self.message,
            signer_ids=[
                (
                    0,
                    0,
                    {
                        "partner_id": signer.id,
                        "role_id": role.id,
                        "pan_sequence": order[role],
                    },
                )
                for role, signer in places
            ],
            **self._pan_options(),
        )

    def action_send(self):
        """All of them or, when something is wrong with one, none."""
        self.ensure_one()
        self._check()
        wizard = self.with_context(pan_queue_mail=True)
        Request = wizard.env["sign.oca.request"]
        requests = Request
        for partner in self.partner_ids:
            requests += Request.create(wizard._request_vals(partner))
        today = fields.Date.to_string(fields.Date.context_today(self))
        batch = f"{self.template_id.name}, {today} #{requests[:1].id}"
        requests.sudo().write({"pan_batch": batch})
        for request in requests:
            wizard._pan_send(request, message=self.message)
        requests._pan_send_queue()
        return {
            "type": "ir.actions.act_window",
            "name": batch,
            "res_model": "sign.oca.request",
            "view_mode": "list,kanban,form",
            "domain": [("pan_batch", "=", batch)],
            "context": {"create": False},
        }


class PanSignManySigner(models.TransientModel):
    _name = "pan.sign.many.signer"
    _description = "Signer who signs all of them"

    wizard_id = fields.Many2one("pan.sign.many", required=True, ondelete="cascade")
    role_id = fields.Many2one("sign.oca.role", string="Role", required=True)
    partner_id = fields.Many2one("res.partner", string="Signer")
