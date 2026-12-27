import json

from odoo import SUPERUSER_ID, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.orm.models import NO_ACCESS
from odoo.tools import format_amount, format_date, format_datetime, formatLang

from . import languages, pdf_pages
from .own_context import own
from .sign_oca_field import TEXTS, walk

# One line through a text for about every line there is.
LINE_HEIGHT = 14
# Of a value in the log. The hash of the fields covers all of it.
MAX_NOTE = 200


class SignOcaRequest(models.Model):
    """The fields of a request: placing them, and what they are once it is sent.

    A value from Odoo is read when the request is sent, with the rights of who sends it.
    One that is read only is part of what the signer is asked to sign: it is kept with
    the request, it is in the log, and the hash of the fields covers it. Any other value
    is an offer, and what counts is what the signer sends.

    Those values are not with the fields: every colleague who signs reads these. The
    page to sign has the ones for its own signer."""

    _name = "sign.oca.request"
    _inherit = ["sign.oca.request", "pan.sign.fields"]

    # Whoever has this can try values until one fits.
    pan_fields_hash = fields.Char(
        string="Fields SHA-256",
        copy=False,
        readonly=True,
        groups=NO_ACCESS,
        help="Of the fields as they were sent: their place, options and read only values.",
    )

    pan_values = fields.Json(string="Filled in", copy=False, groups=NO_ACCESS)

    # -- placing them ------------------------------------------------------

    def get_info(self):
        info = super().get_info()
        record = self._pan_source_record()
        model = record._name if record else False
        return dict(info, fields=self.env["sign.oca.field"]._pan_info(model))

    def add_item(self, item_vals):
        return self.pan_add_items([item_vals])[0]

    def set_item_data(self, item_id, vals):
        self.pan_update_items({item_id: vals})

    def delete_item(self, item_id):
        self.pan_delete_items([item_id])

    def _pan_get_items(self):
        return {int(k): item for k, item in (self.signatory_data or {}).items()}

    def _pan_store_items(self, items, action, names):
        self.signatory_data = {str(number): item for number, item in items.items()}
        self._set_action_log(action, pan_note=", ".join(dict.fromkeys(names)))

    def _pan_create_items(self, vals_list):
        self._ensure_draft()
        items = self._pan_get_items()
        first = number = max(items, default=0) + 1
        for number, vals in enumerate(vals_list, first):
            field = self.env["sign.oca.field"].browse(vals["field_id"])
            items[number] = {
                "role_id": self.signer_ids[:1].role_id.id,
                "tabindex": number,
                "value": False,
                **self._pan_type_vals(field),
                **vals,
                "id": number,
            }
        new = list(range(first, first + len(vals_list)))
        self._pan_store_items(items, "add_field", [items[n]["name"] for n in new])
        return new

    def _pan_type_vals(self, field):
        return {
            "field_id": field.id,
            "field_type": field.field_type,
            "name": field.name,
            "default_value": field.default_value,
            **field._pan_item_vals(),
        }

    def _pan_write_items(self, changes):
        self._ensure_draft()
        items = self._pan_get_items()
        for number, vals in changes.items():
            items[number] = dict(items[number], **vals)
        self._pan_store_items(items, "edit_field", [items[n]["name"] for n in changes])

    def _pan_unlink_items(self, numbers):
        self._ensure_draft()
        items = self._pan_get_items()
        names = [items.pop(number)["name"] for number in sorted(numbers)]
        self._pan_store_items(items, "delete_field", names)

    # -- before it goes out ------------------------------------------------

    def _pan_check_fields(self):
        """Whatever makes a field one that nobody can fill in."""
        _ = self.env._
        types = dict(self.env["sign.oca.field"]._fields["field_type"].selection)
        choices = {}
        for item in self.signatory_data.values():
            name = item.get("name") or ""
            places = [
                item.get(k) for k in ("position_x", "position_y", "width", "height")
            ]
            page = item.get("page")
            if (
                item.get("field_type") not in types
                or not isinstance(page, int)
                or page < 1
                or any(type(place) not in (int, float) for place in places)
                or min(places[2:]) <= 0
            ):
                raise ValidationError(
                    _("The field %(name)s is not right. Place it again.", name=name)
                )
            kind = item["field_type"]
            if kind == "pan_selection" and not item.get("pan_options"):
                raise ValidationError(
                    _("Give %(name)s at least one option.", name=name)
                )
            if kind == "pan_radio":
                choices.setdefault(item.get("pan_group"), []).append(item)
            if item.get("pan_read_only") and (
                kind not in TEXTS
                or not (item.get("pan_link") or item.get("default_value"))
            ):
                raise ValidationError(
                    _(
                        "%(name)s is read only, but nothing fills it in.",
                        name=name,
                    )
                )
        for group, buttons in choices.items():
            roles = {item.get("role_id") for item in buttons}
            asked = {bool(item.get("required")) for item in buttons}
            if (
                not group
                or len(buttons) < 2
                or len(roles | {None}) != 2
                or len(asked) > 1
            ):
                raise ValidationError(
                    _(
                        "%(name)s needs at least two options for the same signer.",
                        name=buttons[0]["name"],
                    )
                )

    def _pan_check_sizes(self, sheets):
        """Whether what goes in a field can be read there."""
        signer = self.signer_ids[:1]
        for item in self.signatory_data.values():
            samples = ["Ab"]
            if item.get("default_value") == pdf_pages.DATE:
                samples = ["00/00/0000"]
            elif item["field_type"] == "pan_selection":
                samples = item["pan_options"]
                if unknown := pdf_pages.unprintable("".join(samples)):
                    raise signer._pan_not_printed(unknown)
            elif item["field_type"] not in (*TEXTS, "pan_stamp"):
                continue
            box = sheets[item["page"] - 1].box
            if not all(signer._pan_font_size(item, box, text) for text in samples):
                raise ValidationError(
                    self.env._(
                        "The field %(name)s is too small. Make it larger.",
                        name=item["name"],
                    )
                )

    def _pan_readers(self):
        """Whose rights decide what may be read: who sends it. When code sends it with the
        rights of Odoo: whoever it is from, made it or started that code, all of them."""
        self.ensure_one()
        users = self.env.user
        if own(self.env, "pan_scheduled"):
            # Nobody gets to read more by scheduling in the name of somebody else.
            return users | self.sudo().user_id
        if self.env.su:
            made_by = self.sudo().create_uid
            users = self.sudo().user_id
            if self.env.uid != SUPERUSER_ID and self.env.user._is_internal():
                users |= self.env.user
            if made_by.id != SUPERUSER_ID and made_by._is_internal():
                users |= made_by
        return users

    def _pan_fill_in(self):
        """Read what comes from Odoo, now that it goes out."""
        self.ensure_one()
        request = self.sudo()
        readers = self._pan_readers()
        sheets = pdf_pages.sheets(request._pan_document())
        data, values, notes = {}, {}, []
        for key, item in (request.signatory_data or {}).items():
            item = {k: v for k, v in item.items() if k != "pan_value"}
            item["value"] = False
            data[str(key)] = item
            signer = request.signer_ids.filtered(
                lambda s, role=item["role_id"]: s.role_id.id == role
            )[:1]
            box = sheets[item["page"] - 1].box
            if item["field_type"] == "pan_strikethrough":
                high = pdf_pages.place_of(item, box)[3]
                item["required"] = False
                item["pan_lines"] = max(1, round(high / LINE_HEIGHT))
            elif item["field_type"] == "pan_stamp":
                values[str(key)] = signer._pan_company_details(readers, item, box)
            elif item["field_type"] in TEXTS:
                fixed = bool(item.get("pan_read_only"))
                if item.get("default_value") == pdf_pages.DATE or not (
                    fixed or item.get("pan_link")
                ):
                    continue
                text = request._pan_read(item, signer, readers)
                if fixed:
                    request._pan_check_fixed(item, signer, box, text)
                    if text:
                        short = " / ".join(text.split("\n"))
                        if len(short) > MAX_NOTE:
                            short = short[:MAX_NOTE] + "..."
                        notes.append(
                            f"{signer.partner_id.name}: {item['name']}: {short}"
                        )
                elif text and pdf_pages.unprintable(text):
                    text = False
                values[str(key)] = text
        request.write({"signatory_data": data, "pan_values": values})
        # As the database gives it back.
        request.flush_recordset(["signatory_data", "pan_values"])
        request.invalidate_recordset(["signatory_data", "pan_values"])
        request.pan_fields_hash = request._pan_fields_digest()
        for note in notes:
            self._set_action_log("pan_saved", pan_note=note)

    def _pan_check_fixed(self, item, signer, box, text):
        """The signer cannot help it when a read only value is not right."""
        _ = self.env._
        if not text:
            if item["required"]:
                raise UserError(
                    _(
                        "%(name)s is read only, but there is nothing to fill in for %(signer)s.",
                        name=item["name"],
                        signer=signer.partner_id.display_name,
                    )
                )
        elif unknown := pdf_pages.unprintable(text):
            raise signer._pan_not_printed(unknown)
        elif not signer._pan_font_size(item, box, text):
            raise signer._pan_too_long(text)

    def _pan_read(self, item, signer, readers):
        """The text for a field, read as each of these users. False: nothing there, or
        an offer they may not read. A read only one they may not read is an error."""
        self.ensure_one()
        fixed = item.get("pan_read_only")
        if item.get("pan_link"):
            path, about = item.get("pan_path"), item["pan_link"] == "signer"
            record = signer.partner_id if about else self._pan_source_record()
            if not record or record._name != item.get("pan_model"):
                record = None
        else:
            path, record = item.get("default_value"), signer.partner_id
        if not record or not walk(record, path):
            if fixed:
                raise UserError(
                    self.env._(
                        "%(name)s cannot be filled in from this record.",
                        name=item["name"],
                    )
                )
            return False
        text = ""
        try:
            for user in readers:
                text = self._pan_value_of(record, path, user, signer)
        except AccessError as error:
            if fixed:
                raise UserError(
                    self.env._(
                        "You may not read what %(name)s is filled in with.",
                        name=item["name"],
                    )
                ) from error
            return False
        text = pdf_pages.plain(text)
        if item["field_type"] == "text":
            return " ".join(text.split()) or False
        return "\n".join(" ".join(t.split()) for t in text.split("\n")).strip() or False

    def _pan_value_of(self, record, path, user, signer):
        """Step by step as this user, in the words of the signer."""
        lang = languages.reads(self.env, signer.partner_id, self.company_id)
        company = self.company_id
        companies = user.company_ids.ids
        if company in user.company_ids:
            companies = [company.id] + [c for c in companies if c != company.id]
        record = record.with_user(user).with_context(
            lang=lang, allowed_company_ids=companies
        )
        *steps, last = path.split(".")
        for name in steps:
            record.check_access("read")
            record._check_field_access(record._fields[name], "read")
            record = record[name]
            if not record:
                return ""
        record.check_access("read")
        field = record._fields[last]
        record._check_field_access(field, "read")
        if (
            last in ("name", "display_name")
            and record == signer.partner_id
            and signer._pan_is_unknown()
        ):
            # Until they sign, the contact of a visitor is called by its address.
            return signer.pan_typed_name
        value = record[last]
        env = record.env
        if field.type == "boolean":
            return env._("Yes") if value else env._("No")
        if field.type == "integer":
            return str(value)
        if field.type == "monetary":
            currency = record[field.get_currency_field(record)]
            if currency:
                return format_amount(env, value, currency, lang_code=lang)
        if field.type in ("float", "monetary"):
            return formatLang(env, value, digits=(field.get_digits(env) or (16, 2))[1])
        if not value:
            return ""
        if field.type == "many2one":
            value.check_access("read")
            return value.display_name
        if field.type == "selection":
            return dict(field._description_selection(env)).get(value, value)
        if field.type == "date":
            return format_date(env, value, lang_code=lang)
        if field.type == "datetime":
            zone = signer.partner_id.tz or self.user_id.tz or "UTC"
            return format_datetime(env, value, tz=zone, lang_code=lang)
        return str(value)

    # -- once it is out ----------------------------------------------------

    def _pan_asked_items(self):
        """The fields with what was read for them. Not for everyone: see pan_values."""
        self.ensure_one()
        request = self.sudo()
        values = request.pan_values or {}
        return {
            key: dict(item, pan_value=values[key]) if key in values else dict(item)
            for key, item in (request.signatory_data or {}).items()
        }

    def _pan_fields_digest(self):
        """The fields as the signers were asked to fill them in, without what they did."""
        self.ensure_one()
        asked = {
            str(key): {k: v for k, v in item.items() if k != "value"}
            for key, item in self._pan_asked_items().items()
        }
        text = json.dumps(asked, sort_keys=True, separators=(",", ":"))
        return pdf_pages.sha256(text.encode())

    def _pan_fields_replaced(self):
        """Whether a request has other fields than were sent."""
        self.ensure_one()
        request = self.sudo()
        if not request.pan_fields_hash:
            return request.state == "0_sent" and not request.pan_imported
        return request._pan_fields_digest() != request.pan_fields_hash
