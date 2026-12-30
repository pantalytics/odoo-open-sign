from datetime import timedelta

from odoo import api, fields, models
from odoo.orm.models import NO_ACCESS

from .pan_sign_fields import options
from .sign_oca_request_send import check_https


def _as_columns(vals):
    if "pan_options" in vals:
        return dict(vals, pan_options="\n".join(vals["pan_options"]) or False)
    return vals


class SignOcaTemplate(models.Model):
    _name = "sign.oca.template"
    _inherit = ["sign.oca.template", "pan.sign.fields"]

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
    pan_may_replace = fields.Boolean(
        string="Signers may be replaced",
        help="Whoever sent it can ask somebody else, or at another address, instead of a signer who has not signed.",
    )
    pan_redirect_url = fields.Char(
        string="Link after signing", help="Shown to the signer after signing."
    )
    pan_favorite_user_ids = fields.Many2many(
        "res.users",
        "pan_sign_template_favorite_rel",
        "template_id",
        "user_id",
        copy=False,
        groups=NO_ACCESS,
    )
    pan_is_favorite = fields.Boolean(
        string="Favorite",
        compute="_compute_pan_is_favorite",
        inverse="_inverse_pan_is_favorite",
        search="_search_pan_is_favorite",
        compute_sudo=True,
    )
    pan_open_count = fields.Integer(string="In progress", compute="_compute_pan_counts")
    pan_signed_count = fields.Integer(string="Signed", compute="_compute_pan_counts")
    pan_can_edit = fields.Boolean(compute="_compute_pan_can_edit")

    @api.constrains("pan_redirect_url")
    def _check_pan_redirect_url(self):
        for template in self:
            check_https(self.env, template.pan_redirect_url)

    @api.depends_context("uid")
    @api.depends("pan_favorite_user_ids")
    def _compute_pan_is_favorite(self):
        for template in self:
            template.pan_is_favorite = self.env.user in template.pan_favorite_user_ids

    def _inverse_pan_is_favorite(self):
        for template in self:
            command = (4 if template.pan_is_favorite else 3, self.env.uid)
            template.sudo().pan_favorite_user_ids = [command]

    def _search_pan_is_favorite(self, operator, value):
        if operator != "in":
            return NotImplemented
        mine = self.sudo()._search([("pan_favorite_user_ids", "in", self.env.uid)])
        return [("id", "in" if True in value else "not in", mine)]

    def write(self, vals):
        if vals.keys() == {"pan_is_favorite"}:
            # A star of one's own is for whoever sees the template.
            self.check_access("read")
            return super(SignOcaTemplate, self.sudo()).write(vals)
        return super().write(vals)

    @api.depends("request_ids.state")
    @api.depends_context("uid")
    def _compute_pan_counts(self):
        groups = self.env["sign.oca.request"]._read_group(
            [("template_id", "in", self.ids), ("state", "in", ("0_sent", "2_signed"))],
            ["template_id", "state"],
            ["__count"],
        )
        counts = {(template.id, state): count for template, state, count in groups}
        for template in self:
            template.pan_open_count = counts.get((template.id, "0_sent"), 0)
            template.pan_signed_count = counts.get((template.id, "2_signed"), 0)

    def action_pan_requests(self):
        """The requests of this template that are in the state of the button."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.name,
            "res_model": "sign.oca.request",
            "view_mode": "list,kanban,form",
            "domain": [("template_id", "=", self.id)],
            "context": {
                "create": False,
                f"search_default_{self.env.context.get('pan_filter') or 'sent'}": 1,
            },
        }

    def copy_data(self, default=None):
        """A copy is of whoever makes it, with the fields where they were."""
        default = dict(default or {})
        copies = super().copy_data(default)
        for template, vals in zip(self, copies, strict=True):
            if "name" not in default:
                vals["name"] = self.env._("%s (copy)", template.name)
            vals.setdefault(
                "item_ids", [(0, 0, v) for v in template.item_ids.copy_data()]
            )
            if "pan_user_id" not in default:
                vals["pan_user_id"] = self.env.uid
        return copies

    def action_pan_duplicate(self):
        self.ensure_one()
        return self.copy().get_formview_action()

    def action_pan_send_many(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Send to Many"),
            "res_model": "pan.sign.many",
            "view_mode": "form",
            "target": "new",
            "context": {"default_template_id": self.id, "active_model": self._name},
        }

    @api.depends_context("uid")
    @api.depends("pan_user_id")
    def _compute_pan_can_edit(self):
        for template in self:
            template.pan_can_edit = template.has_access("write")

    # -- placing fields ----------------------------------------------------

    def get_info(self):
        info = super().get_info()
        model = self.sudo().model_id.model
        return dict(info, fields=self.env["sign.oca.field"]._pan_info(model))

    def add_item(self, item_vals):
        return self.pan_add_items([item_vals])[0]

    def set_item_data(self, item_id, vals):
        self.pan_update_items({item_id: vals})

    def delete_item(self, item_id):
        self.pan_delete_items([item_id])

    def _pan_get_items(self):
        return {item.id: item.get_info() for item in self.item_ids}

    def _pan_create_items(self, vals_list):
        items = self.env["sign.oca.template.item"].create(
            [dict(_as_columns(vals), template_id=self.id) for vals in vals_list]
        )
        return items.ids

    def _pan_write_items(self, changes):
        for number, vals in changes.items():
            self.item_ids.browse(number).write(_as_columns(vals))

    def _pan_unlink_items(self, numbers):
        self.item_ids.browse(sorted(numbers)).unlink()

    # -- a request from it -------------------------------------------------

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

    def _pan_request_vals(self, start=None, sender=None):
        """What a request takes from its template, next to what sign_oca copies. Its days
        count from the day it is sent, where its sender is."""
        self.ensure_one()
        vals = {
            "pan_managed": True,
            "pan_in_order": self.pan_in_order,
            "pan_tag_ids": [(6, 0, self.pan_tag_ids.ids)],
            "pan_may_replace": self.pan_may_replace,
            "pan_redirect_url": self.pan_redirect_url,
        }
        if self.pan_valid_days:
            here = self.with_context(tz=(sender or self.env.user).tz or "UTC")
            today = fields.Date.context_today(here, start or None)
            vals["pan_valid_until"] = today + timedelta(days=self.pan_valid_days)
        return vals

    def _prepare_sign_oca_request_vals_from_record(self, record):
        vals = super()._prepare_sign_oca_request_vals_from_record(record)
        return dict(vals, **self._pan_request_vals())


class SignOcaTemplateItem(models.Model):
    _inherit = "sign.oca.template.item"

    # Placed and forgotten must not mean that a signature can be left out.
    required = fields.Boolean(default=True)
    pan_read_only = fields.Boolean(string="Read only")
    pan_align = fields.Selection(
        [("left", "Left"), ("center", "Center"), ("right", "Right")],
        string="Text alignment",
    )
    pan_options = fields.Text(string="Options", help="One per line.")
    pan_group = fields.Char(help="The buttons of one choice have the same.")

    def get_info(self):
        info = super().get_info()
        info.update(
            field_type=self.field_id.field_type,
            placeholder=self.placeholder or "",
            pan_read_only=self.pan_read_only,
            pan_align=self.pan_align or False,
            pan_options=options(self.pan_options),
            pan_group=self.pan_group or False,
        )
        return info

    def _get_full_info(self):
        return dict(super()._get_full_info(), **self.field_id._pan_item_vals())


class SignOcaTemplateGenerate(models.TransientModel):
    _name = "sign.oca.template.generate"
    _inherit = ["sign.oca.template.generate", "pan.sign.options"]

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
        values["may_replace"] = template.pan_may_replace
        return values

    def generate(self):
        self.ensure_one()
        request = self._generate()
        return self._pan_send(request, self.sign_now, self.message) or request.sign()

    def _generate_vals(self):
        vals = super()._generate_vals()
        lines = self.signer_ids
        line_of = {line.role_id.id: line for line in lines}
        for _command, _id, signer in vals["signer_ids"]:
            line = line_of[signer["role_id"]]
            signer["pan_sequence"] = line.pan_sequence
            signer["pan_extra_auth"] = line.pan_extra_auth
        vals.update(self.template_id._pan_request_vals(self.scheduled_on))
        return dict(vals, pan_in_order=self.pan_in_order, **self._pan_options())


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
