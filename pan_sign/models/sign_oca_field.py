from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.orm.models import NO_ACCESS

# A field of these types holds words, so a value from Odoo can go in it.
TEXTS = ("text", "pan_textarea")
# What a value has to be to be printed. No lists, files or HTML.
PRINTABLE = {
    "boolean",
    "char",
    "date",
    "datetime",
    "float",
    "integer",
    "many2one",
    "monetary",
    "selection",
    "text",
}
# Width and height of a new field, in percent of the page.
SIZES = {
    "text": (25, 2.5),
    "pan_textarea": (35, 8),
    "pan_selection": (25, 2.5),
    "check": (2.5, 1.8),
    "pan_radio": (2.5, 1.8),
    "signature": (25, 6),
    "pan_initial": (9, 4),
    "pan_strikethrough": (30, 2),
    "pan_stamp": (30, 11),
}


def walk(model, path):
    """The fields on a path such as parent_id.country_id.name, or None when it is not
    one: only names of fields, through records, to something that can be printed."""
    found = []
    names = path.split(".") if isinstance(path, str) else []
    for number, name in enumerate(names, 1):
        field = model._fields.get(name)
        if field is None or field.groups == NO_ACCESS:
            return None
        last = number == len(names)
        if field.type not in (PRINTABLE if last else ("many2one",)):
            return None
        found.append(field)
        if not last:
            model = model.env[field.comodel_name]
    return found or None


class SignOcaField(models.Model):
    _inherit = "sign.oca.field"

    field_type = fields.Selection(
        selection_add=[
            ("pan_textarea", "Multiline Text"),
            ("pan_selection", "Selection"),
            ("pan_radio", "Radio Buttons"),
            ("pan_initial", "Initials"),
            ("pan_strikethrough", "Strikethrough"),
            ("pan_stamp", "Stamp"),
        ],
        ondelete={
            "pan_textarea": "set default",
            "pan_selection": "set default",
            "pan_radio": "set default",
            "pan_initial": "set default",
            "pan_strikethrough": "set default",
            "pan_stamp": "set default",
        },
    )
    pan_placeholder = fields.Char(string="Placeholder")
    pan_tip = fields.Char(string="Tip")
    pan_link = fields.Selection(
        [("signer", "Contact of the signer"), ("record", "Related record")],
        string="Linked to",
        help="Filled in from Odoo when a request is sent, as far as the sender may read it.",
    )
    pan_model_id = fields.Many2one(
        "ir.model",
        string="Model",
        ondelete="cascade",
        domain=[("transient", "=", False), ("model", "not like", "sign.oca")],
    )
    pan_model = fields.Char(compute="_compute_pan_model", compute_sudo=True)
    pan_path = fields.Char(string="Linked field")

    @api.depends("pan_link", "pan_model_id")
    def _compute_pan_model(self):
        for field in self:
            if field.pan_link == "signer":
                field.pan_model = "res.partner"
            elif field.pan_link == "record":
                field.pan_model = field.pan_model_id.model
            else:
                field.pan_model = False

    @api.onchange("pan_link", "pan_model_id", "field_type")
    def _onchange_pan_link(self):
        if self.field_type not in TEXTS:
            self.pan_link = False
        if self.pan_link != "record":
            self.pan_model_id = False
        if self.pan_path and (
            self.pan_model not in self.env
            or not walk(self.env[self.pan_model], self.pan_path)
        ):
            self.pan_path = False

    @api.constrains("field_type", "pan_link", "pan_model_id", "pan_path")
    def _check_pan_path(self):
        for field in self.filtered("pan_link"):
            if field.field_type not in TEXTS:
                raise ValidationError(
                    self.env._(
                        "Only a text can be linked to a field: %s", field.display_name
                    )
                )
            if field.pan_model not in self.env or not walk(
                self.env[field.pan_model], field.pan_path
            ):
                raise ValidationError(
                    self.env._(
                        "%(name)s: pick a linked field that can be printed.",
                        name=field.display_name,
                    )
                )

    def _pan_item_vals(self):
        """What a field on a document takes from its type, next to what sign_oca copies."""
        self.ensure_one()
        return {
            "pan_tip": self.pan_tip or False,
            "pan_link": self.pan_link or False,
            "pan_model": self.sudo().pan_model or False,
            "pan_path": self.pan_path or False,
        }

    @api.model
    def _pan_info(self, model):
        """For the editor: what can be placed on a document about this model."""
        return [
            {
                "id": field.id,
                "name": field.name,
                "field_type": field.field_type,
                "placeholder": field.pan_placeholder or "",
                "filled": bool(field.pan_link or field.default_value),
                "size": SIZES.get(field.field_type, SIZES["text"]),
            }
            for field in self.search([])
            if field.pan_link != "record" or field.sudo().pan_model == model
        ]
