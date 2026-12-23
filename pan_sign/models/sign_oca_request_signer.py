import base64
from io import BytesIO
from xml.sax.saxutils import escape

from PIL import Image

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.orm.models import NO_ACCESS
from odoo.tools import format_date

from . import pdf_pages

# What signing leaves behind: written by the methods here, never by a user.
EVIDENCE_FIELDS = {
    "access_token",
    "altered_hash",
    "inalterable_hash",
    "latitude",
    "longitude",
    "pan_email",
    "pan_identified_by",
    "pan_refuse_reason",
    "pan_refused_on",
    "secure_sequence_number",
    "signature_hash",
    "signed_on",
}
# Who signs what: fixed once the request is sent.
IDENTITY_FIELDS = {"partner_id", "request_id", "role_id"}
MAX_TEXT = 1000
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGE_PIXELS = 20_000_000


class SignOcaRequestSigner(models.Model):
    _inherit = "sign.oca.request.signer"

    # The link is the signature: only the mail to the signer carries it.
    access_token = fields.Char(groups=NO_ACCESS)
    access_url = fields.Char(groups=NO_ACCESS, compute_sudo=True)
    signed_on = fields.Datetime(copy=False)
    signature_hash = fields.Char(copy=False)
    latitude = fields.Float(copy=False)
    longitude = fields.Float(copy=False)
    pan_email = fields.Char(
        string="Sent to",
        readonly=True,
        copy=False,
        help="The address the invitation went to.",
    )
    pan_identified_by = fields.Char(
        string="Identified by",
        readonly=True,
        copy=False,
        help="What the signer showed next to the link, such as a code by SMS.",
    )
    pan_refused_on = fields.Datetime(string="Refused on", readonly=True, copy=False)
    pan_refuse_reason = fields.Text(string="Reason", readonly=True, copy=False)

    # -- what a user may change ------------------------------------------

    def _pan_check_draft(self):
        if any(s.request_id.state != "1_draft" for s in self.sudo()):
            raise UserError(
                self.env._("The signers of a sent request can no longer change.")
            )

    @api.model_create_multi
    def create(self, vals_list):
        signers = super().create(vals_list)
        if not self.env.su:
            signers._pan_check_draft()
            if any(s[name] for s in signers.sudo() for name in EVIDENCE_FIELDS):
                raise AccessError(self.env._("Only signing fills in a signature."))
        return signers

    def write(self, vals):
        if not self.env.su:
            if EVIDENCE_FIELDS & vals.keys():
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
        )

    def sign(self):
        signer = self._pan_as_signer()
        signer._portal_ensure_token()
        return super(SignOcaRequestSigner, signer).sign()

    def get_info(self, access_token=False):
        signer = self._pan_as_signer()
        info = super(SignOcaRequestSigner, signer).get_info(access_token=access_token)
        request = signer.request_id
        info["partner"]["pan_date"] = signer._pan_today()
        info["pan_sign"] = {
            "document": request.name,
            "company": request.company_id.name,
            "requested_by": request.user_id.name,
            "signer": signer.partner_id.name,
            "refuse_url": f"/pan_sign/refuse/{signer.id}/{signer.access_token}",
        }
        return info

    def _pan_today(self):
        return format_date(
            self.env, fields.Date.context_today(self), lang_code=self.partner_id.lang
        )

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
        if not signer.pan_email:
            signer.pan_email = signer.partner_id.email
        result = super(SignOcaRequestSigner, signer).action_sign(
            signer._pan_clean_items(items),
            access_token=access_token,
            latitude=latitude,
            longitude=longitude,
        )
        if request.pan_managed and request.state == "2_signed":
            request._pan_finalize()
        return result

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
        self.request_id._pan_tell_sender(
            self.env._("Refused: %s", self.request_id.name),
            self.env._(
                "%(signer)s refused to sign %(document)s.",
                signer=self.partner_id.name,
                document=self.request_id.name,
            ),
            self.pan_refuse_reason,
        )

    def _pan_clean_items(self, items):
        """Take only the values from the browser; where a field sits stays ours.

        The date field is filled here with the day of signing, whatever the
        browser sent.
        """
        date_field = self.env.ref("pan_sign.sign_field_date")
        items = items if isinstance(items, dict) else {}
        clean = {}
        for key, item in (self.request_id.signatory_data or {}).items():
            if item.get("role_id") != self.role_id.id:
                continue
            sent = items.get(key)
            value = sent.get("value") if isinstance(sent, dict) else False
            if item.get("field_id") == date_field.id:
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
            return str(value).strip()[:MAX_TEXT] or False
        try:
            data = base64.b64decode(str(value).rpartition(",")[2], validate=True)
            if len(data) > MAX_IMAGE_BYTES:
                raise ValueError("too large")
            with Image.open(BytesIO(data), formats=("PNG", "JPEG")) as image:
                if image.width * image.height > MAX_IMAGE_PIXELS:
                    raise ValueError("too large")
                image.load()
        except Exception as error:
            raise UserError(
                self.env._(
                    "This signature cannot be read. Draw it, type it or load a smaller image."
                )
            ) from error
        return value

    # -- on the page -------------------------------------------------------

    def _get_pdf_page_text(self, item, box):
        # What the signer typed is text, not the markup a reportlab paragraph reads.
        value = item["value"] and escape(str(item["value"]))
        return super()._get_pdf_page_text(dict(item, value=value), box)

    def _getParagraphStyle(self):
        style = super()._getParagraphStyle()
        style.fontName = pdf_pages.font()
        return style
