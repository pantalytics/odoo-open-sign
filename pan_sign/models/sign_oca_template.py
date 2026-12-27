from datetime import timedelta

from odoo import api, fields, models


class SignOcaTemplate(models.Model):
    _inherit = "sign.oca.template"

    pan_user_id = fields.Many2one(
        "res.users",
        string="Responsible",
        default=lambda self: self.env.user,
        help="May change the template and its fields.",
    )
    pan_user_ids = fields.Many2many(
        "res.users",
        "pan_sign_template_user_rel",
        "template_id",
        "user_id",
        string="Only for",
        help="Empty, here and in Only for groups: everyone who uses Sign. Filled: "
        "these people, the responsible and who may see all documents.",
    )
    pan_group_ids = fields.Many2many(
        "res.groups",
        "pan_sign_template_group_rel",
        "template_id",
        "group_id",
        string="Only for groups",
    )
    pan_tag_ids = fields.Many2many("pan.sign.tag", string="Tags")
    pan_valid_days = fields.Integer(
        string="Valid for (days)",
        help="A request made from this template can be signed for this many days. "
        "0: no end.",
    )
    pan_message = fields.Html(string="Message", sanitize=True)
    pan_in_order = fields.Boolean(
        string="Signing order",
        help="Each signer is asked once the one before has signed. Off: everyone at once.",
    )
    pan_can_edit = fields.Boolean(compute="_compute_pan_can_edit")

    @api.depends_context("uid")
    @api.depends("pan_user_id")
    def _compute_pan_can_edit(self):
        for template in self:
            template.pan_can_edit = template.has_access("write")

    def action_pan_send(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Send for Signature"),
            "res_model": "sign.oca.template.generate",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_template_id": self.id,
                "default_sign_now": self.env.context.get("default_sign_now", False),
            },
        }

    def _pan_request_vals(self):
        """What a request takes from its template, next to what sign_oca copies."""
        self.ensure_one()
        vals = {
            "pan_managed": True,
            "pan_in_order": self.pan_in_order,
            "pan_tag_ids": [(6, 0, self.pan_tag_ids.ids)],
        }
        if self.pan_valid_days:
            today = fields.Date.context_today(self)
            vals["pan_valid_until"] = today + timedelta(days=self.pan_valid_days)
        return vals

    def _prepare_sign_oca_request_vals_from_record(self, record):
        vals = super()._prepare_sign_oca_request_vals_from_record(record)
        return dict(vals, **self._pan_request_vals())


class SignOcaTemplateItem(models.Model):
    _inherit = "sign.oca.template.item"

    # Placed and forgotten must not mean that a signature can be left out.
    required = fields.Boolean(default=True)


class SignOcaTemplateGenerate(models.TransientModel):
    _inherit = "sign.oca.template.generate"

    pan_in_order = fields.Boolean(
        string="Signing order",
        compute="_compute_pan_in_order",
        store=True,
        readonly=False,
        help="Each signer is asked once the one before has signed. Off: everyone at once.",
    )

    @api.depends("template_id")
    def _compute_pan_in_order(self):
        for wizard in self:
            wizard.pan_in_order = wizard.template_id.pan_in_order

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        template = self.env["sign.oca.template"].browse(values.get("template_id"))
        if "message" in fields_list and template.pan_message:
            values["message"] = template.pan_message
        return values

    def _generate_vals(self):
        vals = super()._generate_vals()
        lines = self.signer_ids
        line_of = {line.role_id.id: line for line in lines}
        for _command, _id, signer in vals["signer_ids"]:
            line = line_of[signer["role_id"]]
            signer["pan_sequence"] = line.pan_sequence
            signer["pan_extra_auth"] = line.pan_extra_auth
        vals.update(self.template_id._pan_request_vals())
        return dict(vals, pan_in_order=self.pan_in_order)


class SignOcaTemplateGenerateSigner(models.TransientModel):
    _inherit = "sign.oca.template.generate.signer"
    _order = "pan_sequence, id"

    pan_sequence = fields.Integer(default=10)
    pan_extra_auth = fields.Selection(
        [],
        string="Extra step",
        compute="_compute_pan_extra_auth",
        store=True,
        readonly=False,
        help="What this signer shows next to the link in the mail.",
    )

    @api.depends("role_id")
    def _compute_pan_extra_auth(self):
        for line in self:
            line.pan_extra_auth = line.role_id.sudo().pan_extra_auth
