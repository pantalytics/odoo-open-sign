import base64
import json
from io import BytesIO
from xml.sax.saxutils import escape

from PIL import Image, ImageOps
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
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000
# Larger than any field on paper needs: 300 dots per inch at 10 by 5 cm.
IMAGE_SIZE = (1200, 600)
FONT_SIZES = (10, 9, 8, 7, 6, 5)


class SignOcaRequestSigner(models.Model):
    _inherit = "sign.oca.request.signer"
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
        return self.sudo()

    def _pan_is_open(self):
        self.ensure_one()
        request = self.request_id
        return (
            request.state == "0_sent"
            and not self.signed_on
            and not request._pan_is_expired()
            and self._pan_is_turn()
            and not request._pan_stopped()
        )

    def _pan_may_read(self):
        """The document: while they can sign it, and after they did."""
        self.ensure_one()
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

    def _pan_is_turn(self):
        self.ensure_one()
        return bool(self.signed_on) or self in self.request_id._pan_unsigned()

    def sign(self):
        signer = self._pan_as_signer()
        signer._portal_ensure_token()
        return super(SignOcaRequestSigner, signer).sign()

    def get_info(self, access_token=False):
        signer = self._pan_as_signer()
        info = super(SignOcaRequestSigner, signer).get_info(access_token=access_token)
        request = signer.request_id
        info["partner"]["pan_date"] = signer._pan_today()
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
        }
        return info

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
        if request._pan_is_expired():
            raise UserError(
                self.env._(
                    "This request could be signed until %s.",
                    format_date(self.env, request.pan_valid_until),
                )
            )
        if request.state == "0_sent" and not signer._pan_is_turn():
            raise UserError(
                self.env._("It is not your turn yet. You get a mail when it is.")
            )
        if stopped := request._pan_stopped():
            raise UserError(stopped)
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
        if item["required"] and not item["value"]:
            raise ValidationError(
                self.env._("%(name)s is not filled in.", name=item["name"])
            )

    def _pan_clean_items(self, items):
        """Take only the values from the browser; where a field sits stays ours.

        The date field is filled here with the day of signing, whatever the
        browser sent.
        """
        items = items if isinstance(items, dict) else {}
        clean = {}
        for key, item in (self.request_id.signatory_data or {}).items():
            if item.get("role_id") != self.role_id.id:
                continue
            sent = items.get(key)
            value = sent.get("value") if isinstance(sent, dict) else False
            if item.get("default_value") == pdf_pages.DATE:
                value = self._pan_today()
            else:
                value = self._pan_clean_value(item.get("field_type"), value)
            clean[key] = dict(item, value=value)
        return clean

    def _pan_clean_value(self, field_type, value):
        if field_type == "check":
            return bool(value)
        if not value:
            return False
        if field_type == "text":
            text = " ".join(pdf_pages.plain(value).split())
            if len(text) > MAX_TEXT:
                raise self._pan_too_long(text)
            if unknown := pdf_pages.unprintable(text):
                names = [c if c.isprintable() else pdf_pages.code(c) for c in unknown]
                raise UserError(
                    self.env._(
                        "These characters cannot be printed in the document: %(characters)s. Type the text in Latin, Greek or Cyrillic letters.",
                        characters=" ".join(names[:20]),
                    )
                )
            return text or False
        return self._pan_clean_image(value)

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
        signer = self.with_context(pan_font_size=size)
        return super(SignOcaRequestSigner, signer)._get_pdf_page_text(item, box)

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
        return style
