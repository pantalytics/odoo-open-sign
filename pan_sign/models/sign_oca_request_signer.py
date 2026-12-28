import base64
import json
from io import BytesIO
from xml.sax.saxutils import escape

from PIL import Image, ImageOps
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Paragraph

from odoo import api, fields, models
from odoo.addons.sign_oca.models import sign_oca_request
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.orm.models import NO_ACCESS
from odoo.tools import format_date

from . import pdf_pages
from .own_context import own

# What signing leaves behind: written by the methods here, never by a user.
EVIDENCE_FIELDS = {
    "access_token",
    "altered_hash",
    "inalterable_hash",
    "latitude",
    "longitude",
    "pan_email",
    "pan_identified_by",
    "pan_in_person_by",
    "pan_mailed",
    "pan_person_token",
    "pan_person_until",
    "pan_person_user_id",
    "pan_refuse_reason",
    "pan_refused_on",
    "pan_replaced_on",
    "pan_signed_partner",
    "pan_typed_name",
    "secure_sequence_number",
    "signature_hash",
    "signed_on",
}
# Who signs what: fixed once the request is sent.
IDENTITY_FIELDS = {
    "pan_sequence",
    "pan_extra_auth",
    "partner_id",
    "request_id",
    "role_id",
    "sequence_id",
}
MAX_TEXT = 1000
MAX_LONG_TEXT = 5000
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
# Larger than any field on paper needs: 300 dots per inch at 10 by 5 cm.
IMAGE_SIZE = (1200, 600)
FONT_SIZES = (10, 9, 8, 7, 6, 5)
# Where a colleague's own signature is kept, by type of field.
KEPT = {"signature": "pan_sign_signature", "pan_initial": "pan_sign_initials"}


class SignOcaRequestSigner(models.Model):
    _name = "sign.oca.request.signer"
    _inherit = ["sign.oca.request.signer", "pan.sign.closed"]
    # As they are asked, which is also the order in which they can be dragged.
    _order = "pan_sequence, id"

    # The link is the signature: only the mail to the signer carries it.
    access_token = fields.Char(groups=NO_ACCESS)
    access_url = fields.Char(groups=NO_ACCESS, compute_sudo=True)
    signed_on = fields.Datetime(copy=False)
    signature_hash = fields.Char(copy=False)
    latitude = fields.Float(copy=False)
    longitude = fields.Float(copy=False)
    pan_sequence = fields.Integer(string="Order")
    pan_email = fields.Char(
        string="Sent to",
        readonly=True,
        copy=False,
        help="The address the invitation went to.",
    )
    pan_last_mail_id = fields.Many2one(
        "mail.message",
        string="Last mail",
        copy=False,
        index="btree_not_null",
        ondelete="set null",
        groups=NO_ACCESS,
        help="The last one this signer got from us. Odoo keeps there how it went.",
    )
    pan_mailed = fields.Boolean(
        string="Mailed",
        readonly=True,
        copy=False,
        help="An earlier mail than the last one went out.",
    )
    pan_mail_problem = fields.Char(
        string="Mail did not arrive",
        compute="_compute_pan_mail_problem",
        compute_sudo=True,
    )
    pan_identified_by = fields.Char(
        string="Identified by",
        readonly=True,
        copy=False,
        help="What the signer showed next to the link, such as a code by SMS.",
    )
    pan_signed_partner = fields.Integer(
        copy=False,
        readonly=True,
        help="The number of the contact at signing. Merging contacts changes the signer.",
    )
    pan_refused_on = fields.Datetime(string="Refused on", readonly=True, copy=False)
    pan_refuse_reason = fields.Text(string="Reason", readonly=True, copy=False)

    @api.depends_context("lang")
    @api.depends(
        "signed_on",
        "request_id.state",
        "pan_last_mail_id.notification_ids.notification_status",
        "pan_last_mail_id.notification_ids.failure_type",
    )
    def _compute_pan_mail_problem(self):
        """Why somebody who still has to sign did not get our last mail. Read where Odoo
        keeps it: a mail fails after the request was saved, or bounces days later."""
        for signer in self:
            failed = self.env["mail.notification"]
            if signer.request_id.state == "0_sent" and not signer.signed_on:
                failed = signer.pan_last_mail_id.notification_ids.filtered(
                    lambda n: n.notification_status in ("exception", "bounce")
                )
            signer.pan_mail_problem = (
                failed[0].format_failure_reason() if failed else False
            )

    # -- what a user may change ------------------------------------------

    def _pan_check_draft(self):
        if any(s.request_id.state != "1_draft" for s in self.sudo()):
            raise UserError(
                self.env._("The signers of a sent request can no longer change.")
            )
        self.request_id._pan_check_not_scheduled()

    def _pan_evidence_fields(self):
        """Bridge modules add theirs."""
        return EVIDENCE_FIELDS

    def _pan_closed_fields(self):
        # Without its sequence a signature gets no hash.
        return self._pan_evidence_fields() | {"pan_last_mail_id", "sequence_id"}

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("pan_extra_auth"):
                role = self.env["sign.oca.role"].browse(vals.get("role_id"))
                vals["pan_extra_auth"] = role.sudo().pan_extra_auth
        signers = super().create(vals_list)
        if not self.env.su:
            signers._pan_check_draft()
            evidence = self._pan_evidence_fields()
            if any(s[name] for s in signers.sudo() for name in evidence):
                raise AccessError(self.env._("Only signing fills in a signature."))
        return signers

    def write(self, vals):
        if not self.env.su:
            if self._pan_evidence_fields() & vals.keys():
                raise AccessError(self.env._("Only signing fills in a signature."))
            if IDENTITY_FIELDS & vals.keys():
                self._pan_check_draft()
        result = super().write(vals)
        if not self.env.su and "request_id" in vals:
            self._pan_check_draft()
        return result

    def unlink(self):
        if not self.env.su:
            self._pan_check_draft()
        return super().unlink()

    # -- signing -----------------------------------------------------------

    def _pan_as_signer(self):
        """The signing link comes in as superuser, after its token was checked.
        Anybody else signs for themselves only."""
        self.ensure_one()
        if not self.env.su and self.sudo().partner_id != self.env.user.partner_id:
            raise AccessError(self.env._("Only the signer can do this."))
        if self.sudo().pan_replaced_on:
            raise AccessError(self.env._("Only the signer can do this."))
        return self.sudo()

    def _pan_is_open(self):
        self.ensure_one()
        request = self.request_id
        return (
            request.state == "0_sent"
            and not self.pan_replaced_on
            and not self.signed_on
            and not request._pan_is_expired()
            and self._pan_is_turn()
            and not request._pan_stopped()
        )

    def _pan_may_read(self):
        """The document: while they can sign it, and after they did."""
        self.ensure_one()
        if self.pan_replaced_on:
            return False
        state = self.request_id.state
        return (
            self._pan_is_open()
            or state == "2_signed"
            or bool(self.signed_on and state != "3_cancel")
        )

    def _pan_has_address(self):
        """Whether a mail to this signer goes anywhere."""
        self.ensure_one()
        own = self.sudo()
        return own.partner_id.active and bool(own.partner_id.email or own.pan_email)

    def _pan_mail_went_out(self):
        """Whether a mail with the link left Odoo, as far as Odoo heard."""
        self.ensure_one()
        if self.pan_mailed:
            return True
        last = self.pan_last_mail_id
        told = last.notification_ids.filtered(
            lambda n: n.res_partner_id == self.partner_id
        )
        if not told:
            # Odoo throws away old ones that were sent.
            return bool(last)
        # Who reads in Odoo got no mail.
        return any(
            n.notification_type == "email"
            and n.notification_status in ("process", "pending", "sent")
            for n in told
        )

    def _pan_is_turn(self):
        self.ensure_one()
        return bool(self.signed_on) or self in self.request_id._pan_unsigned()

    def _pan_check_open(self):
        """Why this signer cannot sign now, in words for them."""
        self.ensure_one()
        if self.signed_on:
            return
        _ = self.env._
        request = self.request_id
        if request._pan_is_expired():
            raise UserError(
                _(
                    "This request could be signed until %s.",
                    format_date(self.env, request.pan_valid_until),
                )
            )
        if request.state == "1_draft":
            raise UserError(_("This request was not sent yet."))
        if request.state != "0_sent":
            raise UserError(_("This request is closed."))
        if not self._pan_is_turn():
            raise UserError(_("It is not your turn yet. You get a mail when it is."))
        if stopped := request._pan_stopped():
            raise UserError(stopped)

    def sign(self):
        signer = self._pan_as_signer()
        signer._pan_check_open()
        signer._portal_ensure_token()
        return super(SignOcaRequestSigner, signer).sign()

    def get_info(self, access_token=False):
        signer = self._pan_as_signer()
        info = super(SignOcaRequestSigner, signer).get_info(access_token=access_token)
        request = signer.request_id
        info["partner"]["pan_date"] = signer._pan_today()
        info["items"] = {
            key: signer._pan_item_info(item)
            for key, item in request._pan_asked_items().items()
        }
        if signer._pan_is_unknown():
            info["partner"]["name"] = signer.pan_typed_name
        info["pan_sign"] = {
            "document": request.name,
            "company": request.company_id.name,
            "requested_by": request.user_id.name,
            "signer": info["partner"]["name"],
            # Not filled in on the page: the signer types these in letters it can print.
            "unprintable": [
                key
                for key, value in info["partner"].items()
                if isinstance(value, str) and pdf_pages.unprintable(value)
            ],
            "refuse_url": f"/pan_sign/refuse/{signer.id}/{signer._pan_token()}",
            "documents": [
                {"id": d.id, "name": d.name, "page": d.first_page}
                for d in request._pan_envelope()
            ],
            "kept": signer._pan_kept(),
        }
        return info

    def _pan_item_info(self, item):
        """Where a value comes from is for the sender, and what is filled in for one
        signer is not for another."""
        hidden = {"pan_link", "pan_model", "pan_path"}
        if item.get("role_id") != self.role_id.id or (
            not item.get("pan_read_only") and self._pan_stands_in()
        ):
            hidden.add("pan_value")
        return {k: v for k, v in item.items() if k not in hidden}

    def _pan_own_user(self):
        """The colleague who signs while logged in as themselves. The link alone is not
        enough: it could have been forwarded."""
        if self._pan_is_here():
            # Somebody else signs on the device of this user.
            return self.env["res.users"]
        user = self.request_id._pan_visitor()
        if user and user._is_internal() and user.partner_id == self.partner_id:
            return user.sudo()
        return self.env["res.users"]

    def _pan_kept(self):
        """The signature and the initials this colleague made before."""
        user = self._pan_own_user().with_context(bin_size=False)
        return {
            kind: "data:image/png;base64," + image.decode()
            for kind, name in KEPT.items()
            if user and (image := user[name])
        }

    def _pan_keep(self):
        """For the next document."""
        user = self._pan_own_user()
        if not user:
            return
        made = {}
        for item in self.request_id.signatory_data.values():
            if item["role_id"] == self.role_id.id and item["value"]:
                if name := KEPT.get(item["field_type"]):
                    made.setdefault(name, item["value"].partition(",")[2])
        if made:
            user.write(made)

    def _pan_today(self):
        """The day it is where the signer is, or else where the sender is."""
        zone = self.partner_id.tz or self.request_id.user_id.tz
        here = self.with_context(tz=zone or self.env.context.get("tz"))
        today = fields.Date.context_today(here)
        text = format_date(self.env, today, lang_code=self.partner_id.lang)
        # Dates in Chinese or Arabic, for one, have characters the font does not have.
        return fields.Date.to_string(today) if pdf_pages.unprintable(text) else text

    def action_sign(self, items, access_token=False, latitude=False, longitude=False):
        signer = self._pan_as_signer()
        request = signer.request_id
        signer._pan_check_open()
        if not signer.sequence_id:
            # Without one there is no hash. A draft can lose it.
            signer.sequence_id = signer._get_sequence()
        if not signer.pan_email:
            signer.pan_email = signer.partner_id.email
        signer = signer.with_context(
            pan_sheets=pdf_pages.sheets(request._pan_document())
        )
        items = signer._pan_clean_items(items)
        if signer.pan_extra_auth and request.state == "0_sent" and not signer.signed_on:
            # Nobody is asked for a code while the fields are not right yet.
            for item in items.values():
                signer._check_signable(item)
            answer = self.env.context.get("pan_extra")
            step = signer._pan_auth()._pan_step(
                signer, answer if isinstance(answer, dict) else {}
            )
            if step is not True:
                # Not signed. Returned, because an error would undo the count of tries.
                return {"pan_extra": dict(step, method=signer.pan_extra_auth)}
        # Not earlier: who stops at the extra step may still sign from their own mail.
        if by := own(self.env, "pan_in_person_by"):
            signer.pan_in_person_by = by
        signer._pan_take_typed_name()
        result = super(SignOcaRequestSigner, signer).action_sign(
            items,
            access_token=access_token,
            latitude=latitude,
            longitude=longitude,
        )
        signer.pan_signed_partner = signer.partner_id.id
        signer._pan_keep()
        request.pan_data_hash = pdf_pages.sha256(request._pan_document())
        if request.pan_managed and request.state == "2_signed":
            request._pan_finalize()
        else:
            request._pan_invite_next()
        signer._pan_signed_in_person()
        # Back to the link that this signature came in by.
        return dict(result, url=signer._pan_url())

    def _pan_refuse(self, reason, access_token=False):
        """The signer says no: nobody can sign any more and the sender hears why."""
        self.ensure_one()
        if not self._pan_is_open():
            raise UserError(self.env._("This request is closed."))
        self.write(
            {
                "pan_refused_on": fields.Datetime.now(),
                "pan_refuse_reason": (reason or "").strip()[:MAX_TEXT] or False,
            }
        )
        self.request_id.state = "3_cancel"
        self._set_action_log("pan_refused", access_token=access_token)
        _ = self.request_id._pan_for_sender().env._
        self.request_id._pan_tell_sender(
            _("Refused: %s", self.request_id.name),
            _(
                "%(signer)s refused to sign %(document)s.",
                signer=self.partner_id.name,
                document=self.request_id.name,
            ),
            self.pan_refuse_reason,
        )

    def _check_signable(self, item):
        """The same check, in the language of the signer."""
        if item["field_type"] == "pan_radio":
            # One of the buttons is enough: _pan_clean_items looks at all of them.
            return
        if item["required"] and not item["value"]:
            raise self._pan_not_filled_in(item)

    def _pan_not_filled_in(self, item):
        return ValidationError(
            self.env._("%(name)s is not filled in.", name=item["name"])
        )

    def _pan_clean_items(self, items):
        """Take only the values from the browser; where a field sits stays ours.

        The date field is filled here with the day of signing and a read only field
        with what was sent, whatever the browser sent.
        """
        items = items if isinstance(items, dict) else {}
        clean, choices = {}, {}
        for key, item in self.request_id._pan_asked_items().items():
            if item.get("role_id") != self.role_id.id:
                continue
            sent = items.get(key)
            value = sent.get("value") if isinstance(sent, dict) else False
            if item.get("default_value") == pdf_pages.DATE:
                value = self._pan_today()
            elif item.get("pan_read_only"):
                value = item.get("pan_value") or False
            else:
                value = self._pan_clean_value(item, value)
            clean[key] = dict(item, value=value)
            if item.get("field_type") == "pan_radio":
                choices.setdefault(item.get("pan_group"), []).append(clean[key])
        for buttons in choices.values():
            chosen = [button for button in buttons if button["value"]]
            if len(chosen) > 1:
                raise ValidationError(
                    self.env._(
                        "Choose one option for %(name)s.", name=buttons[0]["name"]
                    )
                )
            if buttons[0]["required"] and not chosen:
                raise self._pan_not_filled_in(buttons[0])
        return clean

    def _pan_clean_value(self, item, value):
        kind = item.get("field_type")
        if kind in ("check", "pan_radio", "pan_strikethrough"):
            return bool(value)
        if not value:
            return False
        if kind == "pan_selection":
            if value not in (item.get("pan_options") or []):
                raise ValidationError(
                    self.env._(
                        "Choose one of the options for %(name)s.", name=item["name"]
                    )
                )
            return value
        if kind == "text":
            return self._pan_clean_text(" ".join(pdf_pages.plain(value).split()))
        if kind == "pan_textarea" or (
            kind == "pan_stamp" and not str(value).startswith("data:")
        ):
            lines = pdf_pages.plain(value).splitlines()
            text = "\n".join(" ".join(line.split()) for line in lines)
            return self._pan_clean_text(text.strip(), MAX_LONG_TEXT)
        return self._pan_clean_image(value)

    def _pan_clean_text(self, text, longest=MAX_TEXT):
        if len(text) > longest:
            raise self._pan_too_long(text)
        if unknown := pdf_pages.unprintable(text):
            raise self._pan_not_printed(unknown)
        return text or False

    def _pan_not_printed(self, unknown):
        names = [c if c.isprintable() else pdf_pages.code(c) for c in unknown]
        return UserError(
            self.env._(
                "These characters cannot be printed in the document: %(characters)s. Type the text in Latin, Greek or Cyrillic letters.",
                characters=" ".join(names[:20]),
            )
        )

    def _pan_clean_image(self, value):
        """A new PNG of what was read here, so the page gets exactly that. The size of
        a field, not of a photo: it is kept in the request and sent to every signer."""
        too_large = UserError(
            self.env._(
                "This image is too large. Load one of at most %(bytes)s MB and %(pixels)s megapixels, or draw or type your signature.",
                bytes=MAX_IMAGE_BYTES // 1024**2,
                pixels=MAX_IMAGE_PIXELS // 10**6,
            )
        )
        try:
            data = base64.b64decode(str(value).rpartition(",")[2], validate=True)
            if len(data) > MAX_IMAGE_BYTES:
                raise too_large
            # Opening reads the size only; the pixels are not unpacked yet.
            with Image.open(BytesIO(data), formats=("PNG", "JPEG")) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise too_large
                # A JPEG can be unpacked at a part of its size. It may be on its side.
                image.draft(None, (max(IMAGE_SIZE), max(IMAGE_SIZE)))
                drawn = ImageOps.exif_transpose(image).convert("RGBA")
                drawn.thumbnail(IMAGE_SIZE)
        except UserError:
            raise
        except Image.DecompressionBombError as error:
            raise too_large from error
        except Exception as error:
            raise UserError(
                self.env._(
                    "This signature cannot be read. Draw it, type it or load a smaller image."
                )
            ) from error
        paper = Image.new("RGBA", drawn.size, "white")
        shades = Image.alpha_composite(paper, drawn).convert("L").getextrema()
        if shades[1] - shades[0] < 16:
            raise UserError(self.env._("This signature is empty. Draw or type it."))
        png = BytesIO()
        if drawn.getextrema()[3][0] == 255:
            drawn = drawn.convert("RGB")
        drawn.save(png, format="PNG")
        return "data:image/png;base64," + base64.b64encode(png.getvalue()).decode()

    # -- the hash of a signature -------------------------------------------

    def _string_to_hash(self):
        """With the contact as it was at signing: merging contacts is no alteration."""
        text = super()._string_to_hash()
        if not self.pan_signed_partner and not self.pan_in_person_by:
            return text
        values = json.loads(text)
        if self.pan_signed_partner:
            values["partner_id"] = str(self.pan_signed_partner)
        if self.pan_in_person_by:
            values["pan_in_person_by"] = str(self.pan_in_person_by.id)
        return json.dumps(values, sort_keys=True, separators=(",", ":"))

    def _compute_altered_hash(self):
        result = super()._compute_altered_hash()
        for signer in self:
            # A merge deletes the contact. While it is there, the signer was replaced.
            was = signer.pan_signed_partner
            if was and was != signer.partner_id.id:
                if self.env["res.partner"].sudo().browse(was).exists():
                    signer.altered_hash = bool(signer.inalterable_hash)
        return result

    # -- on the page -------------------------------------------------------

    def _pan_sheet(self, number):
        sheets = self.env.context.get("pan_sheets")
        return (sheets or pdf_pages.sheets(self.request_id._pan_document()))[number - 1]

    def _get_pdf_page(self, item, box):
        """sign_oca hands over the size of the paper. The signer saw a page that may be
        turned or cropped, so it is drawn on that and then put on the paper."""
        sheet = self._pan_sheet(item["page"])
        page = super()._get_pdf_page(item, sheet.box)
        if item["value"] and not page:
            raise UserError(
                self.env._("%(name)s cannot be put on the page.", name=item["name"])
            )
        return page and sheet.place(page)

    def _get_pdf_page_text(self, item, box):
        value = item["value"]
        if not value:
            return super()._get_pdf_page_text(item, box)
        size = self._pan_font_size(item, box, value)
        if not size:
            raise self._pan_too_long(value)
        # Printed as the signer typed it, whichever version of sign_oca is here.
        if not hasattr(sign_oca_request, "escape"):
            item = dict(item, value=escape(str(value)))
        signer = self.with_context(pan_font_size=size, pan_align=item.get("pan_align"))
        return super(SignOcaRequestSigner, signer)._get_pdf_page_text(item, box)

    def _get_pdf_page_pan_selection(self, item, box):
        return self._get_pdf_page_text(item, box)

    def _get_pdf_page_pan_textarea(self, item, box):
        """From the top of the field down, as it is typed."""
        value = item["value"]
        if not value:
            return False
        size = self._pan_font_size(item, box, value)
        if not size:
            raise self._pan_too_long(value)
        signer = self.with_context(pan_font_size=size, pan_align=item.get("pan_align"))
        text = Paragraph(
            escape(value).replace("\n", "<br/>"), style=signer._getParagraphStyle()
        )
        left, bottom, width, height = pdf_pages.place_of(item, box)

        def paint(can):
            _width, used = text.wrap(width, height)
            text.drawOn(can, left, bottom + height - used)

        return pdf_pages.drawing(box, paint)

    def _get_pdf_page_pan_stamp(self, item, box):
        if str(item["value"] or "").startswith("data:"):
            return self._get_pdf_page_pan_initial(item, box)
        return self._get_pdf_page_pan_textarea(item, box)

    def _get_pdf_page_pan_initial(self, item, box):
        """As large as it fits, in its own proportions: the same initials go in every
        field, whatever its size."""
        if not item["value"]:
            return False
        image = ImageReader(BytesIO(base64.b64decode(item["value"].partition(",")[2])))
        place = pdf_pages.place_of(item, box)
        return pdf_pages.drawing(
            box,
            lambda can: can.drawImage(
                image, *place, mask="auto", preserveAspectRatio=True, anchor="c"
            ),
        )

    def _get_pdf_page_pan_radio(self, item, box):
        """A circle, also for what was not chosen: that is an answer too."""
        left, bottom, width, height = pdf_pages.place_of(item, box)
        middle, radius = (left + width / 2, bottom + height / 2), min(width, height) / 2

        def paint(can):
            can.setLineWidth(max(0.7, radius / 6))
            can.circle(*middle, radius * 0.9, stroke=1, fill=0)
            if item["value"]:
                can.circle(*middle, radius * 0.5, stroke=0, fill=1)

        return pdf_pages.drawing(box, paint)

    def _get_pdf_page_pan_strikethrough(self, item, box):
        if not item["value"]:
            return False
        left, bottom, width, height = pdf_pages.place_of(item, box)
        lines = item.get("pan_lines") or 1

        def paint(can):
            can.setLineWidth(1.2)
            for number in range(lines):
                y = bottom + height * (number + 0.5) / lines
                can.line(left, y, left + width, y)

        return pdf_pages.drawing(box, paint)

    def _pan_company_details(self, readers, item, box):
        """What is offered for a stamp: the company of the signer, as far as whoever
        sends it may read that."""
        details = []
        try:
            for user in readers:
                details = [
                    self.request_id._pan_value_of(
                        self.partner_id, f"commercial_partner_id.{name}", user, self
                    )
                    for name in ("name", "contact_address", "vat")
                ]
        except AccessError:
            return False
        lines = pdf_pages.plain("\n".join(d for d in details if d)).splitlines()
        lines = [" ".join(line.split()) for line in lines]
        text = "\n".join(dict.fromkeys(line for line in lines if line))
        if pdf_pages.unprintable(text) or not self._pan_font_size(item, box, text):
            return False
        return text or False

    def _pan_too_long(self, text):
        return UserError(
            self.env._("This text does not fit in its field: %s", text[:60])
        )

    def _pan_font_size(self, item, box, text):
        """The largest size at which the text stays in its field, or False."""
        width = item["width"] / 100 * float(box.width)
        height = item["height"] / 100 * float(box.height)
        for size in FONT_SIZES:
            style = self.with_context(pan_font_size=size)._getParagraphStyle()
            printed = escape(str(text)).replace("\n", "<br/>")
            paragraph = Paragraph(printed, style=style)
            if width > size and paragraph.wrap(width, height)[1] <= height:
                return size
        return False

    def _getParagraphStyle(self):
        style = super()._getParagraphStyle()
        style.fontName = pdf_pages.font()
        style.fontSize = self.env.context.get("pan_font_size", FONT_SIZES[0])
        style.leading = style.fontSize * 1.2
        style.alignment = pdf_pages.ALIGN.get(self.env.context.get("pan_align"), 0)
        return style
