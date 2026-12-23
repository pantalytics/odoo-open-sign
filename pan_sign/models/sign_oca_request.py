import base64
from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.http import request as http_request
from odoo.tools import format_date
from odoo.tools.pdf import merge_pdf

from . import pdf_pages

SIGNATURE_TYPE = (
    "Simple electronic signature (eIDAS, Regulation (EU) No 910/2014, art. 3(10))"
)


class SignOcaRequest(models.Model):
    _inherit = "sign.oca.request"

    pan_managed = fields.Boolean(
        string="Sent with Sign Pro",
        copy=False,
        help="Mails go out on the source record, the signed PDF with its audit trail comes back on it.",
    )
    pan_message = fields.Html(string="Message", sanitize=True)
    pan_original_hash = fields.Char(
        string="Original document SHA-256", copy=False, readonly=True
    )
    pan_signed_hash = fields.Char(
        string="Signed document SHA-256", copy=False, readonly=True
    )
    pan_reminder_days = fields.Integer(
        string="Remind every (days)",
        default=3,
        help="Unsigned signers get the invitation again after this many days. 0 turns reminders off.",
    )
    pan_reminder_max = fields.Integer(string="At most (reminders)", default=3)
    pan_reminder_count = fields.Integer(
        string="Reminders sent", copy=False, readonly=True
    )
    pan_last_sent = fields.Datetime(string="Last sent", copy=False, readonly=True)
    pan_completed_on = fields.Datetime(string="Completed on", copy=False, readonly=True)
    pan_signed_attachment_id = fields.Many2one(
        "ir.attachment", string="Signed document", copy=False, readonly=True
    )
    pan_valid_until = fields.Date(
        string="Valid until",
        help="Nobody can sign after this day, and the request is cancelled.",
    )
    pan_tag_ids = fields.Many2many("pan.sign.tag", string="Tags")
    pan_imported = fields.Boolean(
        string="Made in the Sign app used before",
        copy=False,
        readonly=True,
        help="The log and the signed document were made there and came along as they were.",
    )

    # -- source record ---------------------------------------------------

    def _pan_source_record(self):
        self.ensure_one()
        record = self.sudo().record_ref
        return record.exists() if record else None

    def _pan_mail_target(self):
        """Mails are posted on the source record, so they thread there."""
        record = self._pan_source_record()
        return (record._name, record.id) if record else (self._name, self.id)

    # -- mails -------------------------------------------------------------

    def _pan_notify(self, signers, template_xmlid, attachment_ids=None):
        self.ensure_one()
        template = self.env.ref(template_xmlid).sudo()
        model, res_id = self._pan_mail_target()
        author = self.user_id.partner_id
        for signer in signers:
            signer.sudo()._portal_ensure_token()
            subject = template._render_field("subject", signer.ids, compute_lang=True)[
                signer.id
            ]
            body = template._render_field("body_html", signer.ids, compute_lang=True)[
                signer.id
            ]
            self.env["mail.thread"].sudo().message_notify(
                model=model,
                res_id=res_id,
                partner_ids=signer.partner_id.ids,
                subject=subject,
                body=body,
                author_id=author.id,
                email_from=author.email_formatted or self.company_id.email_formatted,
                subtype_xmlid="mail.mt_comment",
                email_layout_xmlid="mail.mail_notification_light",
                mail_auto_delete=False,
                attachment_ids=attachment_ids or [],
            )

    def add_item(self, item_vals):
        return super().add_item({"required": True, **item_vals})

    def action_send(self, sign_now=False, message=""):
        managed = self.filtered("pan_managed")
        for record in self - managed:
            super(SignOcaRequest, record).action_send(
                sign_now=sign_now, message=message
            )
        for record in managed:
            if record.state != "1_draft":
                continue
            if not record.signer_ids:
                raise ValidationError(self.env._("Add at least one signer first."))
            if not record.signatory_data:
                raise ValidationError(
                    self.env._("Place at least one field on the document first.")
                )
            record._set_action_log("validate")
            vals = {"state": "0_sent", "pan_last_sent": fields.Datetime.now()}
            if message:
                vals["pan_message"] = message
            if not record.pan_original_hash:
                vals["pan_original_hash"] = pdf_pages.sha256(
                    base64.b64decode(record.data)
                )
            record.write(vals)
            signers = record.signer_ids
            if sign_now:
                signers = signers.filtered(
                    lambda s: s.partner_id != self.env.user.partner_id
                )
            record._pan_notify(signers, "pan_sign.mail_template_sign_invite")
            source = record._pan_source_record()
            if source and hasattr(source, "message_post"):
                source.message_post(
                    body=self.env._(
                        "Sent %(document)s for signature to %(signers)s.",
                        document=record.name,
                        signers=", ".join(
                            record.signer_ids.mapped("partner_id.display_name")
                        ),
                    ),
                    subtype_xmlid="mail.mt_note",
                )

    def action_send_signed_request(self):
        # Sign Pro sends its own copy, with the audit trail, once all have signed.
        for record in self.filtered(lambda r: not r.pan_managed):
            super(SignOcaRequest, record).action_send_signed_request()

    def action_pan_remind(self):
        for record in self.filtered(lambda r: r.pan_managed and r.state == "0_sent"):
            record._pan_remind()

    def _pan_remind(self):
        self.ensure_one()
        unsigned = self.signer_ids.filtered(lambda s: not s.signed_on)
        if not unsigned:
            return
        self._pan_notify(unsigned, "pan_sign.mail_template_sign_reminder")
        self.sudo().write(
            {
                "pan_reminder_count": self.pan_reminder_count + 1,
                "pan_last_sent": fields.Datetime.now(),
            }
        )
        self._set_action_log("pan_reminder")

    @api.model
    def _cron_pan_sign_reminders(self):
        now, today = fields.Datetime.now(), fields.Date.context_today(self)
        due = self.search(
            [
                ("pan_managed", "=", True),
                ("state", "=", "0_sent"),
                "|",
                ("pan_reminder_days", ">", 0),
                ("pan_valid_until", "!=", False),
            ]
        )
        for record in due:
            if record.pan_valid_until and record.pan_valid_until < today:
                record.state = "3_cancel"
                record._set_action_log("pan_expired")
                continue
            if (
                not record.pan_reminder_days
                or record.pan_reminder_count >= record.pan_reminder_max
            ):
                continue
            if (
                record.pan_last_sent
                and record.pan_last_sent + timedelta(days=record.pan_reminder_days)
                > now
            ):
                continue
            record._pan_remind()

    # -- completion --------------------------------------------------------

    def _pan_audit_trail_pdf(self):
        self.ensure_one()
        _ = self.env._
        logs = (
            self.env["sign.oca.request.log"]
            .sudo()
            .search([("request_id", "=", self.id)], order="date, id")
        )
        actions = dict(logs._fields["action"]._description_selection(self.env))
        record = self._pan_source_record()

        def utc(value):
            return f"{fields.Datetime.to_string(value)} UTC" if value else ""

        facts = [
            (_("Document"), self.name),
            (_("Request"), f"#{self.id}"),
            (_("Related record"), record.display_name if record else ""),
            (_("Sent by"), f"{self.user_id.name} <{self.user_id.email or ''}>"),
            (_("Company"), self.company_id.name),
            (_("Created"), utc(self.create_date)),
            (_("Completed"), utc(self.pan_completed_on)),
            (_("Original document SHA-256"), self.pan_original_hash or ""),
            (_("Signed document SHA-256"), self.pan_signed_hash or ""),
            (_("Signature type"), SIGNATURE_TYPE),
            (
                _("How signers were identified"),
                _(
                    "A personal link sent to the signer's email address. Whoever opens it can sign."
                ),
            ),
        ]
        signer_rows = []
        for signer in self.signer_ids:
            sign_log = logs.filtered(
                lambda log, s=signer: log.signer_id == s and log.action == "sign"
            )[-1:]
            signer_rows.append(
                (
                    signer.partner_id.name,
                    signer.partner_id.email or "",
                    utc(signer.signed_on),
                    sign_log.ip or "",
                    sign_log.pan_user_agent or "",
                )
            )
        event_rows = [
            (
                utc(log.date),
                actions.get(log.action, log.action),
                (log.signer_id.partner_id or log.partner_id).name or "",
                log.ip or "",
            )
            for log in logs
        ]
        labels = {
            "signer_header": [
                _("Signer"),
                _("Email"),
                _("Signed on"),
                _("IP"),
                _("Browser"),
            ],
            "event_header": [_("When"), _("What"), _("Who"), _("IP")],
            "footer": _(
                "The signed document SHA-256 covers the pages before this audit trail. "
                "Recompute it on those pages to check nothing changed."
            ),
        }
        return pdf_pages.audit_trail_page(
            _("Audit trail"), facts, signer_rows, event_rows, labels
        )

    def _pan_finalize(self):
        self.ensure_one()
        if self.state != "2_signed" or self.pan_completed_on:
            return
        _ = self.env._
        signed_pdf = base64.b64decode(self.data)
        self.sudo().write(
            {
                "pan_signed_hash": pdf_pages.sha256(signed_pdf),
                "pan_completed_on": fields.Datetime.now(),
            }
        )
        self._set_action_log("pan_completed")
        final_pdf = merge_pdf([signed_pdf, self._pan_audit_trail_pdf()])
        model, res_id = self._pan_mail_target()
        filename = (
            self.name if self.name.lower().endswith(".pdf") else f"{self.name}.pdf"
        )
        attachment = (
            self.env["ir.attachment"]
            .sudo()
            .create(
                {
                    "name": filename.replace(".pdf", _(" (signed).pdf")),
                    "raw": final_pdf,
                    "mimetype": "application/pdf",
                    "res_model": model,
                    "res_id": res_id,
                }
            )
        )
        self.sudo().pan_signed_attachment_id = attachment
        source = self._pan_source_record()
        if source and hasattr(source, "message_post"):
            source.sudo().message_post(
                body=Markup("%s")
                % _("%(document)s is signed by everyone.", document=self.name),
                attachment_ids=attachment.ids,
                subtype_xmlid="mail.mt_note",
                author_id=self.env.ref("base.partner_root").id,
            )
        else:
            self.sudo().message_post(
                body=_("Signed by everyone."),
                attachment_ids=attachment.ids,
                subtype_xmlid="mail.mt_note",
            )
        self._pan_notify(
            self.signer_ids, "pan_sign.mail_template_sign_completed", attachment.ids
        )


class SignOcaRequestSigner(models.Model):
    _inherit = "sign.oca.request.signer"

    pan_email = fields.Char(
        string="Email when signed",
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

    def get_info(self, access_token=False):
        info = super().get_info(access_token=access_token)
        request = self.request_id
        info["partner"]["pan_date"] = format_date(
            self.env, fields.Date.context_today(self), lang_code=self.partner_id.lang
        )
        info["pan_sign"] = {
            "document": request.name,
            "company": request.company_id.name,
            "requested_by": request.user_id.name,
            "signer": self.partner_id.name,
        }
        return info

    def action_sign(self, items, access_token=False, latitude=False, longitude=False):
        self.ensure_one()
        request = self.request_id
        until = request.pan_valid_until
        if until and until < fields.Date.context_today(self):
            raise UserError(self.env._("This request could be signed until %s.", until))
        if request.pan_managed:
            self.sudo().pan_email = self.partner_id.email
            items = self._pan_clean_items(items)
        result = super().action_sign(
            items, access_token=access_token, latitude=latitude, longitude=longitude
        )
        if request.pan_managed and request.state == "2_signed":
            request._pan_finalize()
        return result

    def _pan_clean_items(self, items):
        """Take only the values from the browser; where a field sits stays ours.

        The date field is filled here with the day of signing, whatever the
        browser sent.
        """
        date_field = self.env.ref("pan_sign.sign_field_date")
        today = format_date(
            self.env, fields.Date.context_today(self), lang_code=self.partner_id.lang
        )
        clean = {}
        for key, item in (self.request_id.signatory_data or {}).items():
            if item.get("role_id") != self.role_id.id:
                continue
            value = (items.get(key) or items.get(str(key)) or {}).get("value", False)
            if item.get("field_id") == date_field.id:
                value = today
            clean[key] = dict(item, value=value)
        return clean


class SignOcaRequestLog(models.Model):
    _inherit = "sign.oca.request.log"

    action = fields.Selection(
        selection_add=[
            ("pan_reminder", "Reminder sent"),
            ("pan_completed", "Completed"),
            ("pan_saved", "Filled in"),
            ("pan_changed", "Changed"),
            ("pan_refused", "Refused"),
            ("pan_expired", "Expired"),
        ],
        ondelete={
            "pan_reminder": "cascade",
            "pan_completed": "cascade",
            "pan_saved": "cascade",
            "pan_changed": "cascade",
            "pan_refused": "cascade",
            "pan_expired": "cascade",
        },
    )
    pan_user_agent = fields.Char(string="Browser")
    pan_latitude = fields.Float(string="Latitude", digits=(10, 7))
    pan_longitude = fields.Float(string="Longitude", digits=(10, 7))
    pan_hash = fields.Char(
        string="Hash",
        help="The hash the Sign app used before kept with this event.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        agent = False
        if http_request and hasattr(http_request, "httprequest"):
            agent = (http_request.httprequest.user_agent.string or "")[:255]
        if agent:
            for vals in vals_list:
                vals.setdefault("pan_user_agent", agent)
        return super().create(vals_list)
