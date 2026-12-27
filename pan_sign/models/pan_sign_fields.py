import base64
import uuid

from odoo import models
from odoo.exceptions import UserError, ValidationError

from . import pdf_pages
from .sign_oca_field import SIZES

# What the editor changes of a field on a document. The rest comes from its type.
EDITABLE = {
    "height",
    "page",
    "pan_align",
    "pan_options",
    "pan_read_only",
    "placeholder",
    "position_x",
    "position_y",
    "required",
    "role_id",
    "width",
}
# The buttons of one choice share these.
OF_CHOICE = {"placeholder", "required", "role_id"}
MIN_CHOICES = 2


def options(lines):
    """The options of a selection: one per line, as they are printed, each one once."""
    lines = lines.split("\n") if isinstance(lines, str) else lines or []
    clean = (" ".join(pdf_pages.plain(line).split()) for line in lines)
    return list(dict.fromkeys(option for option in clean if option))


class PanSignFields(models.AbstractModel):
    """Placing fields on a document: the same on a template, where each field is a
    record, and on a draft request, where all are in one value."""

    _name = "pan.sign.fields"
    _description = "Fields on a document"

    # -- where they are kept -----------------------------------------------

    def _pan_get_items(self):
        """{number: what it is}"""
        raise NotImplementedError()

    def _pan_create_items(self, vals_list):
        """Place them and return their numbers."""
        raise NotImplementedError()

    def _pan_write_items(self, changes):
        raise NotImplementedError()

    def _pan_unlink_items(self, numbers):
        raise NotImplementedError()

    # -- for the editor ----------------------------------------------------

    def pan_add_items(self, vals_list, every_page=False):
        """Place fields. A new choice gets its two buttons; copies of the buttons of a
        choice are a choice of their own."""
        self.ensure_one()
        self.check_access("write")
        fields = self.env["sign.oca.field"]
        groups, new = {}, []
        for given in vals_list:
            field = fields.browse(int(given["field_id"])).exists()
            if not field:
                raise UserError(self.env._("This field type is gone."))
            width, height = SIZES.get(field.field_type, SIZES["text"])
            vals = {
                "page": 1,
                "position_x": 10,
                "position_y": 10,
                "width": width,
                "height": height,
                "required": field.field_type != "pan_strikethrough",
                "placeholder": field.pan_placeholder or "",
                **{k: v for k, v in given.items() if k in EDITABLE},
                "field_id": field.id,
            }
            vals = self._pan_clean_vals(field.field_type, vals)
            if field.field_type != "pan_radio":
                new.append(vals)
                continue
            group = given.get("pan_group")
            if group:
                vals["pan_group"] = groups.setdefault(group, uuid.uuid4().hex)
                new.append(vals)
                continue
            vals["pan_group"] = uuid.uuid4().hex
            new += [vals, self._pan_below(vals)]
        if every_page:
            pages = range(1, self._pan_page_count() + 1)
            new = [dict(vals, page=page) for vals in new for page in pages]
        return self._pan_items_of(self._pan_create_items(new))

    def pan_update_items(self, changes):
        """{number: what changes}"""
        self.ensure_one()
        self.check_access("write")
        items = self._pan_get_items()
        clean = {}
        for number, given in changes.items():
            number = int(number)
            item = self._pan_item(items, number)
            vals = {k: v for k, v in given.items() if k in EDITABLE}
            kind = item["field_type"]
            field = self.env["sign.oca.field"].browse(int(given.get("field_id") or 0))
            if field and field.id != item["field_id"]:
                if not field.exists() or "pan_radio" in (kind, field.field_type):
                    raise UserError(self.env._("Delete this field and place another."))
                kind = field.field_type
                vals |= self._pan_type_vals(field)
            vals = self._pan_clean_vals(kind, vals)
            clean.setdefault(number, {}).update(vals)
            shared = {k: v for k, v in vals.items() if k in OF_CHOICE}
            if shared:
                for other in self._pan_choice(items, number):
                    clean.setdefault(other, {}).update(shared)
        self._pan_write_items(clean)
        return self._pan_items_of(clean)

    def pan_add_option(self, number):
        """One more button for a choice."""
        self.ensure_one()
        self.check_access("write")
        items = self._pan_get_items()
        last = max(self._pan_choice(items, int(number)))
        vals = {
            k: v for k, v in self._pan_item(items, last).items() if k in EDITABLE
        } | {
            "field_id": items[last]["field_id"],
            "pan_group": items[last]["pan_group"],
        }
        return self._pan_items_of(self._pan_create_items([self._pan_below(vals)]))

    def pan_delete_items(self, numbers):
        """Delete them, with what is left of a choice when that is one button."""
        self.ensure_one()
        self.check_access("write")
        items = self._pan_get_items()
        gone = {int(n) for n in numbers} & items.keys()
        for number in list(gone):
            choice = set(self._pan_choice(items, number))
            if choice and len(choice - gone) < MIN_CHOICES:
                gone |= choice
        self._pan_unlink_items(gone)
        return sorted(gone)

    # -- parts of these ----------------------------------------------------

    def _pan_item(self, items, number):
        if number not in items:
            raise UserError(self.env._("This field is gone. Open the document again."))
        return items[number]

    def _pan_choice(self, items, number):
        """The numbers of the buttons that belong to this one, itself included."""
        item = self._pan_item(items, number)
        group = item.get("pan_group")
        if item["field_type"] != "pan_radio" or not group:
            return []
        return [n for n, other in items.items() if other.get("pan_group") == group]

    def _pan_items_of(self, numbers):
        items = self._pan_get_items()
        return [items[number] for number in numbers]

    def _pan_below(self, vals):
        """The next button of a choice: under this one, or above it at the bottom."""
        step = vals["height"] * 1.5
        top = vals["position_y"] + step
        if top + vals["height"] > 100:
            top = max(0, vals["position_y"] - step)
        return dict(vals, position_y=top)

    def _pan_clean_vals(self, field_type, vals):
        if "pan_options" in vals:
            vals["pan_options"] = options(vals["pan_options"])
        if field_type == "pan_strikethrough":
            # What the signer may strike out is up to the signer.
            vals["required"] = False
        for name in ("position_x", "position_y", "width", "height"):
            if name in vals:
                value = vals[name]
                if type(value) not in (int, float) or not 0 <= value <= 100:
                    raise ValidationError(self.env._("Keep the field on the page."))
        if "page" in vals and not 0 < int(vals["page"]) <= self._pan_page_count():
            raise ValidationError(self.env._("Keep the field on the page."))
        for name in ("required", "pan_read_only"):
            if name in vals:
                vals[name] = bool(vals[name])
        if "placeholder" in vals:
            vals["placeholder"] = str(vals["placeholder"] or "")
        if vals.get("pan_align") not in (None, False, *pdf_pages.ALIGN):
            raise ValidationError(self.env._("Align left, center or right."))
        return vals

    def _pan_type_vals(self, field):
        """What changes with the type of a field."""
        return {"field_id": field.id}

    def _pan_page_count(self):
        data = self.with_context(bin_size=False).data
        return pdf_pages.page_count(base64.b64decode(data or b""))
