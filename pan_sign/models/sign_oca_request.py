import base64
import logging
import uuid
from datetime import timedelta

from markupsafe import Markup

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request as http_request
from odoo.orm.models import NO_ACCESS
from odoo.tools import email_normalize_all

from . import languages, pdf_pages
from .own_context import Own, own

_logger = logging.getLogger(__name__)

INVITE = "pan_sign.mail_template_sign_invite"

# Written by the methods here, never by a user.
STATUS_FIELDS = {
    "current_hash",
    "pan_batch",
    "pan_completed_on",
    "pan_data_hash",
    "pan_fields_hash",
    "pan_file_hash",
    "pan_imported",
    "pan_joined_hash",
    "pan_last_sent",
    "pan_original_hash",
    "pan_original_kept",
    "pan_original_pdf",
    "pan_posts_on_record",
    "pan_printed",
    "pan_record_digest",
    "pan_reminder_count",
    "pan_replaces_open",
    "pan_scheduled_by",
    "pan_scheduled_on",
    "pan_share_id",
    "pan_signed_attachment_id",
    "pan_signed_hash",
    "pan_signed_pdf",
    "pan_values",
    "signed",
    "state",
}
# What the signers were asked to sign: fixed once the request is sent.
CONTENT_FIELDS = {
    "ask_location",
    "company_id",
    "data",
    "filename",
    "name",
    "pan_all_signer_ids",
    "pan_attachment_ids",
    "pan_cc_ids",
    "pan_document_ids",
    "pan_in_order",
    "pan_in_person",
    "pan_managed",
    "pan_may_replace",
    "pan_redirect_url",
    "record_ref",
    "signatory_data",
    "signer_ids",
    "template_id",
    "user_id",
}
# Fixed as well while it waits to be sent, though they may change after sending.
SCHEDULED_FIELDS = {
    "active",
    "pan_message",
    "pan_reminder_days",
    "pan_reminder_max",
    "pan_valid_until",
}


def _name(record, field):
    return record._fields[field]._description_string(record.env)


def one_by_one(records):
    """Each record without those before and after it in memory: a request has a document
    and the pictures of its signatures, and Odoo reads up to a thousand at once."""
    for record in records:
        yield record.with_prefetch()
        record.env.flush_all()
        record.env.invalidate_all()


class RecordReference(fields.Reference):
    """Nothing, instead of an error, when the app of the record is not here any more."""

    def convert_to_record(self, value, record):
        if value and value.partition(",")[0] not in record.env:
            return None
        return super().convert_to_record(value, record)


class SignOcaRequest(models.Model):
    _name = "sign.oca.request"
    _inherit = ["sign.oca.request", "pan.sign.closed"]

    record_ref = RecordReference()

    pan_managed = fields.Boolean(
        string="Sent with Sign Pro",
        default=True,
        help="Mails go out on the source record, the signed PDF with its audit trail comes back on it.",
    )
    pan_posts_on_record = fields.Boolean(
        string="Posts on the record",
        copy=False,
        readonly=True,
        help="Whether the sender may post on the record. If not, the messages and the signed PDF stay on this request.",
    )
    pan_message = fields.Html(string="Message", sanitize=True)
    pan_in_order = fields.Boolean(
        string="Signing order",
        help="Each signer is asked once the one before has signed. Off: everyone at once.",
    )
    pan_record_digest = fields.Char(
        copy=False,
        readonly=True,
        groups=NO_ACCESS,
        help="What the record said when it was printed for this request.",
    )
    pan_printed = fields.Selection(
        [("yes", "Yes"), ("no", "No")],
        copy=False,
        readonly=True,
        help="Whether the document is a print of the record. Empty: made before this was kept.",
    )
    pan_replaces_open = fields.Boolean(
        copy=False,
        readonly=True,
        help="Sending it cancels the earlier print of the record that is still open.",
    )
    pan_original_hash = fields.Char(
        string="Original document SHA-256", copy=False, readonly=True
    )
    pan_original_pdf = fields.Binary(
        string="Document as sent",
        copy=False,
        readonly=True,
        help="The document gets the signatures on it; this one stays as it went out.",
    )
    pan_original_kept = fields.Boolean(
        copy=False,
        readonly=True,
        help="Before 19.0.1.3.0 only the hash was kept.",
    )
    pan_data_hash = fields.Char(
        copy=False,
        readonly=True,
        help="SHA-256 of the document with the signatures it has so far.",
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
    pan_signed_pdf = fields.Binary(
        string="Signed document with audit trail",
        copy=False,
        readonly=True,
        help="Kept with the request. The copy on the record is for reading.",
    )
    pan_file_hash = fields.Char(
        string="Signed copy SHA-256",
        copy=False,
        readonly=True,
        help="Of the file the signers got, audit trail included.",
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

    pan_share_id = fields.Many2one(
        "pan.sign.share",
        string="Asked for on a link",
        copy=False,
        readonly=True,
        index="btree_not_null",
        ondelete="restrict",
    )

    pan_can_edit = fields.Boolean(compute="_compute_pan_can_edit")
    pan_refusal = fields.Char(compute="_compute_pan_refusal", string="Refused by")
    pan_altered = fields.Char(compute="_compute_pan_altered", string="Altered")
    pan_mail_problem = fields.Text(
        compute="_compute_pan_mail_problem",
        compute_sudo=True,
        string="Mail did not arrive",
    )

    @api.depends_context("uid")
    @api.depends("user_id")
    def _compute_pan_can_edit(self):
        for record in self:
            record.pan_can_edit = record.has_access("write")

    @api.depends("signer_ids.pan_refused_on")
    def _compute_pan_refusal(self):
        for record in self:
            refused = record.sudo().signer_ids.filtered("pan_refused_on")[:1]
            parts = [refused.partner_id.name, refused.pan_refuse_reason]
            record.pan_refusal = ": ".join(p for p in parts if p) or False

    @api.depends_context("lang")
    @api.depends("signer_ids.pan_mail_problem")
    def _compute_pan_mail_problem(self):
        """A line for each signer whose last mail did not arrive."""
        for record in self:
            record.pan_mail_problem = "\n".join(
                f"{signer.partner_id.name} ({signer.pan_email}): {signer.pan_mail_problem}"
                for signer in record.signer_ids.sorted(lambda s: (s.pan_sequence, s.id))
                if signer.pan_mail_problem
            )

    @api.depends(
        "state",
        "data",
        "pan_data_hash",
        "pan_fields_hash",
        "pan_file_hash",
        "pan_original_hash",
        "pan_original_pdf",
        "pan_signed_hash",
        "pan_signed_pdf",
        "pan_values",
        "signatory_data",
    )
    def _compute_pan_altered(self):
        """The files that are not what they were when they were hashed: changed in the
        database or on the disk, because Odoo itself does not let anyone."""
        for record in self:
            record.pan_altered = ", ".join(record._pan_altered_files()) or False

    def _pan_altered_files(self):
        self.ensure_one()
        request = self.sudo().with_context(bin_size=False)
        # A hash that is gone is as bad as another one, where there has to be one. What
        # was sent or signed before this module, or in another app, never had it.
        files = []
        if request.pan_original_kept or request.pan_original_pdf:
            files.append(("pan_original_pdf", request.pan_original_hash))
        if request.pan_signed_pdf or request.pan_file_hash:
            files.append(("pan_signed_pdf", request.pan_file_hash))
        ours = request.pan_completed_on and not request.pan_imported
        if request.state == "2_signed" and (ours or request.pan_signed_hash):
            files.append(("data", request.pan_signed_hash))
        altered = [
            self.env._("Document") if field == "data" else _name(request, field)
            for field, kept in files
            if pdf_pages.sha256(base64.b64decode(request[field] or b"")) != kept
        ]
        if request.state != "1_draft":
            altered += [
                document.name
                for document in request.pan_document_ids
                if pdf_pages.sha256(document._pan_content()) != document.file_hash
            ]
        if request._pan_document_replaced():
            altered.append(self.env._("Document"))
        if request._pan_fields_replaced():
            altered.append(self.env._("Fields"))
        signed = request.signer_ids.filtered("inalterable_hash")
        altered += signed.filtered("altered_hash").mapped("partner_id.display_name")
        return altered

    @api.depends("signer_ids")
    @api.depends_context("uid")
    def _compute_signer_id(self):
        # The contact of the user, also when that contact belongs to a company.
        partner = self.env.user.partner_id
        for record in self:
            own = record.signer_ids.filtered(lambda s: s.partner_id == partner)
            record.signer_id = own.filtered("is_allow_signature")[:1] or own[:1]

    # -- what a user may change ------------------------------------------

    def _pan_status_fields(self):
        """Bridge modules add theirs."""
        return STATUS_FIELDS

    def _pan_closed_fields(self):
        return self._pan_status_fields()

    @api.model_create_multi
    def create(self, vals_list):
        typed = any(vals.get("pan_joined_hash") for vals in vals_list)
        records = super().create(vals_list)
        records._pan_check_files()
        # The documents of a template are in it by now, with the hash of all of them.
        status = self._pan_status_fields() - {"state", "pan_joined_hash"}
        if not self.env.su and any(
            typed or r.state != "1_draft" or any(r[name] for name in status)
            for r in records.sudo()
        ):
            raise AccessError(self.env._("A new request starts as a draft."))
        return records

    def write(self, vals):
        if not self.env.su:
            if self._pan_status_fields() & vals.keys():
                raise AccessError(
                    self.env._("Send, sign or cancel a request to change its status.")
                )
            if CONTENT_FIELDS & vals.keys() and any(
                r.state != "1_draft" for r in self.sudo()
            ):
                raise UserError(self.env._("A sent request can no longer change."))
            if (CONTENT_FIELDS | SCHEDULED_FIELDS) & vals.keys():
                self._pan_check_not_scheduled()
            self._pan_check_joined(vals)
        before = {
            r: r.pan_valid_until
            for r in self
            if "pan_valid_until" in vals and r.state != "1_draft"
        }
        result = super().write(vals)
        if "pan_attachment_ids" in vals:
            self._pan_check_files()
        for record, old in before.items():
            new = record.pan_valid_until
            if new != old:
                note = f"{self._fields['pan_valid_until']._description_string(self.env)}: {old or '-'} > {new or '-'}"
                record._set_action_log("pan_changed", pan_note=note)
        return result

    def _pan_was_sent(self):
        """Whether anyone was ever asked to sign this, now or in the app used before."""
        self.ensure_one()
        request = self.sudo()
        sent = self.env["sign.oca.request.log"].sudo()
        return bool(
            request.state in ("0_sent", "2_signed")
            or request.pan_last_sent
            or request.pan_imported
            or any(request.signer_ids.mapped("signed_on"))
            or sent.search_count(
                [("request_id", "=", self.id), ("action", "=", "validate")], limit=1
            )
        )

    @api.ondelete(at_uninstall=False)
    def _unlink_except_sent(self):
        """The log goes with its request, so what was once sent stays."""
        if not self.env.su and any(record._pan_was_sent() for record in self):
            raise UserError(self.env._("A request that was sent cannot be deleted."))

    def cancel(self):
        self.check_access("write")
        for record in self.sudo():
            if record.state not in ("1_draft", "0_sent"):
                raise UserError(self.env._("This request is closed."))
            record.write({"pan_scheduled_on": False, "pan_scheduled_by": False})
            super(SignOcaRequest, record).cancel()

    def _pan_document(self):
        self.ensure_one()
        return base64.b64decode(self.with_context(bin_size=False).data or b"")

    def _pan_document_replaced(self):
        """Whether an open request has another document than was sent, or than the last
        signer left."""
        self.ensure_one()
        kept = self.sudo().pan_data_hash
        if self.state != "0_sent" or (self.pan_imported and not kept):
            return False
        return pdf_pages.sha256(self.sudo()._pan_document()) != kept

    def _pan_stopped(self):
        """Why nobody can sign this open request, or False."""
        self.ensure_one()
        if self.state != "0_sent":
            return False
        if self._pan_document_replaced():
            return self.env._(
                "This document was changed after it was sent. Ask for a new one."
            )
        if self._pan_fields_replaced():
            return self.env._(
                "The fields of this document were changed after it was sent. Ask for a new one."
            )
        return self._pan_record_changed()

    def _pan_record_changed(self):
        """What to say when the record is not what was printed any more, or False."""
        self.ensure_one()
        record = self._pan_source_record()
        # A record of an app that has nothing to do with Sign has no digest.
        if hasattr(record, "_pan_sign_changed") and record._pan_sign_changed(
            self.sudo().pan_record_digest
        ):
            return record._pan_sign_changed_text()
        return False

    def _pan_is_expired(self):
        self.ensure_one()
        until = self.pan_valid_until
        # The day of the sender, whoever asks.
        here = self.with_context(tz=self.sudo().user_id.tz or "UTC")
        return bool(until and until < fields.Date.context_today(here))

    def _pan_visitor(self):
        """The user behind a page of the portal that runs as superuser, or None."""
        if self.env.uid != SUPERUSER_ID or not http_request:
            return None
        if not hasattr(http_request, "httprequest"):
            return None
        if http_request.session.uid == SUPERUSER_ID:
            return None
        user = self.env["res.users"].browse(http_request.session.uid or [])
        return user or self.env.ref("base.public_user")

    # -- in whose words ----------------------------------------------------

    def _pan_for_sender(self):
        """For what the sender reads: a signer or the cron makes it happen."""
        self.ensure_one()
        user = self.sudo().user_id
        return self.with_context(
            lang=languages.reads(self.env, user.partner_id, self.sudo().company_id)
        )

    def _pan_for_everyone(self):
        """For what is in the signed document."""
        self.ensure_one()
        request = self.sudo()
        return self.with_context(
            lang=languages.shared(
                self.env, request.signer_ids.partner_id, request.company_id
            )
        )

    def _pan_cancel_for(self, record, reason):
        """Its record is cancelled or gone, by a user or by a customer in the portal."""
        self.ensure_one()
        visitor = self._pan_visitor()
        who = {}
        if visitor:
            partner = visitor.partner_id
            if visitor._is_public():
                partner = record._pan_sign_default_signers()[:1] or partner
            who = {"partner_id": partner.id, "uid": visitor.id}
            self._track_set_author(partner)
        request = self.with_context(pan_log_as=Own(who))
        request.cancel()
        request.message_post(
            body=reason,
            subtype_xmlid="mail.mt_note",
            **({"author_id": who["partner_id"]} if who else {}),
        )

    def _set_action_log_vals(self, action, **kwargs):
        who = own(self.env, "pan_log_as") or {}
        return super()._set_action_log_vals(action, **{**who, **kwargs})

    def _get_action_log_ip(self):
        if own(self.env, "pan_by_odoo"):
            # The visitor is somebody else. This is what the cron has as well.
            return "0.0.0.0"
        # The address Odoo itself uses: a proxy's word counts in proxy mode only.
        if not http_request or not hasattr(http_request, "httprequest"):
            return super()._get_action_log_ip()
        return http_request.httprequest.remote_addr

    # -- source record ---------------------------------------------------

    def _pan_source_record(self):
        self.ensure_one()
        record = self.sudo().record_ref
        return record.exists() if record else None

    def _pan_may_post(self, record):
        """Whether the user may post on the record, as the chatter itself decides it:
        write access for most models, read access for some."""
        access = record._mail_get_operation_for_mail_message_operation("create")
        operation = access.get(record)
        return bool(operation) and record.has_access(operation)

    def _pan_thread(self):
        """Where messages and the signed PDF go: the source record, so they thread
        there, or this request when the sender may not post on that record.

        Decided once, when it is sent, by the rights of whoever sends it. They are what
        the sender could do at that moment; signing is done by somebody else, maybe
        weeks later, and must not end elsewhere because the sender changed teams."""
        self.ensure_one()
        record = self._pan_source_record() if self.sudo().pan_posts_on_record else None
        return record or self.sudo()

    def _pan_open_prints(self, record):
        """The prints of a record that are still open and this user may cancel: their
        own, or everyone's when they may change a record that has one at a time. Other
        documents about the record are not in the way."""
        domain = [
            ("record_ref", "=", f"{record._name},{record.id}"),
            ("state", "=", "0_sent"),
            ("pan_printed", "in", (False, "yes")),
            ("template_id", "=", False),
        ]
        if (
            hasattr(record, "_pan_sign_replaces_open")
            and record._pan_sign_replaces_open()
            and record.has_access("write")
        ):
            return self.sudo().search(domain)
        return self.search(domain)._filtered_access("write")

    # -- whose turn it is --------------------------------------------------

    def _pan_unsigned(self):
        """Who has to sign now: everyone who has not, or the next one in line."""
        self.ensure_one()
        waiting = self.signer_ids.filtered(lambda s: not s.signed_on)
        if self.pan_in_order:
            waiting = waiting.sorted(lambda s: (s.pan_sequence, s.id))[:1]
        return waiting

    def _pan_invite_next(self):
        """In order: the one before has signed, so the next one gets the link."""
        self.ensure_one()
        if not self.pan_in_order or self.state != "0_sent":
            return
        if self._pan_goes_on_here():
            # The next one gets the same device, or a reminder later.
            self.pan_last_sent = fields.Datetime.now()
            return
        # Odoo asks, while it is the one before whose browser is here.
        self.with_context(pan_by_odoo=Own(True))._pan_invite(
            self.with_context(pan_by_odoo=Own(True))._pan_unsigned(),
            INVITE,
            "pan_sent",
        )
        self.write({"pan_last_sent": fields.Datetime.now(), "pan_reminder_count": 0})

    # -- mails -------------------------------------------------------------

    def _pan_notify(self, signers, template_xmlid, attachment_ids=None):
        self.ensure_one()
        template = self.env.ref(template_xmlid, raise_if_not_found=False)
        thread = self._pan_thread()
        author = self.user_id.partner_id
        for signer in signers:
            signer.sudo()._portal_ensure_token()
            subject, body = self._pan_mail_text(signer, template)
            if template_xmlid == INVITE:
                body += self._pan_terms(signer)
            message = (
                self.env["mail.thread"]
                .with_context(pan_sign_invitation=True)
                .sudo()
                .message_notify(
                    model=thread._name,
                    res_id=thread.id,
                    partner_ids=signer.partner_id.ids,
                    subject=subject,
                    body=body,
                    author_id=author.id,
                    email_from=author.email_formatted
                    or self.company_id.email_formatted,
                    subtype_xmlid="mail.mt_comment",
                    email_layout_xmlid="mail.mail_notification_light",
                    mail_auto_delete=False,
                    attachment_ids=attachment_ids or [],
                    force_send=not self.env.context.get("pan_queue_mail"),
                )
            )
            # The mail has the signer's own link. The message Odoo keeps, which the
            # sender can read, has one that opens for the signer only.
            if message:
                message.with_context(pan_sign_invitation=False).body = message.body
            own = signer.sudo()
            if own.pan_last_mail_id and own._pan_mail_went_out():
                own.pan_mailed = True
            own.pan_last_mail_id = message

    def _pan_mail_text(self, signer, template):
        """From the mail template, or the document and its link when that was deleted."""
        if signer.sudo()._pan_is_unknown():
            return self._pan_share_mail_text(signer)
        if not template:
            url = signer.get_base_url() + signer.sudo().access_url
            return self.name, Markup('<p><a href="%s">%s</a></p>') % (url, self.name)
        render = template.sudo()._render_field
        return tuple(
            render(part, signer.ids, compute_lang=True)[signer.id]
            for part in ("subject", "body_html")
        )

    def _pan_invite(self, signers, template_xmlid, action):
        """Mail the link, and write down which address it went to. A link is for one
        address: when that changed, the signer gets a new one and the old one stops.
        Odoo mails nobody who is archived and says nothing, so the sender is told."""
        lost = signers.filtered(lambda s: not s._pan_has_address())
        if lost:
            names = ", ".join(lost.sudo().mapped("partner_id.display_name"))
            _ = self._pan_for_sender().env._
            self._pan_tell_sender(
                _("Not asked to sign: %s", names),
                _(
                    "%(names)s cannot be mailed about %(document)s: the contact is archived or has no email address.",
                    names=names,
                    document=self.name,
                ),
            )
        signers -= lost
        if not signers:
            return
        for signer in signers:
            own = signer.sudo()
            address = own.partner_id.email or own.pan_email
            # In order, nobody was mailed the link before their turn.
            mailed = own.pan_email or not self.pan_in_order
            if mailed and email_normalize_all(address) != email_normalize_all(
                own.pan_email
            ):
                # What is known of the mails is about the link that stops here.
                own.write(
                    {
                        "access_token": str(uuid.uuid4()),
                        "pan_mailed": False,
                        "pan_last_mail_id": False,
                    }
                )
            own.pan_email = address
            signer._set_action_log(action, pan_note=address)
        files = self.sudo().pan_attachment_ids if template_xmlid == INVITE else None
        self._pan_notify(signers, template_xmlid, files and files.ids)

    def _pan_tell_sender(
        self, subject, text, detail=False, attachment_ids=None, also=None
    ):
        """Mail whoever sent the request, and leave a note there. ``also``: a user."""
        self.ensure_one()
        body = Markup("<p>%s</p>") % text
        if detail:
            body += Markup("<p>%s</p>") % detail
        thread = self._pan_thread()
        self.env["mail.thread"].sudo().message_notify(
            model=thread._name,
            res_id=thread.id,
            partner_ids=(self.user_id | (also or self.user_id)).partner_id.ids,
            subject=subject,
            body=body,
            author_id=self.env.ref("base.partner_root").id,
            email_from=self.company_id.email_formatted
            or self.user_id.partner_id.email_formatted,
            email_layout_xmlid="mail.mail_notification_light",
            attachment_ids=attachment_ids or [],
        )
        if hasattr(thread, "message_post"):
            thread.message_post(
                body=body,
                attachment_ids=attachment_ids or [],
                subtype_xmlid="mail.mt_note",
                author_id=self.env.ref("base.partner_root").id,
            )

    def _pan_check_sendable(self):
        """Whatever would stop a signer later is told to the sender now."""
        self.ensure_one()
        _ = self.env._
        signers = self.signer_ids
        if not signers:
            raise ValidationError(_("Add at least one signer first."))
        if not self.signatory_data:
            raise ValidationError(_("Place at least one field on the document first."))
        nobody = signers.filtered(lambda s: not s.partner_id.email)
        if nobody:
            raise UserError(
                _(
                    "These signers have no email address: %(names)s",
                    names=", ".join(nobody.mapped("partner_id.display_name")),
                )
            )
        self._pan_check_copies()
        archived = signers.filtered(lambda s: not s.partner_id.active)
        if archived:
            raise UserError(
                _(
                    "These signers are archived contacts: %(names)s",
                    names=", ".join(archived.mapped("partner_id.display_name")),
                )
            )
        if len(signers.role_id) < len(signers):
            raise ValidationError(_("Give every signer a role of their own."))
        self._pan_check_fields()
        used = {item.get("role_id") for item in self.signatory_data.values()}
        empty = signers.filtered(lambda s: s.role_id.id not in used)
        if empty:
            raise ValidationError(
                _(
                    "Place a field for %(names)s first.",
                    names=", ".join(empty.mapped("partner_id.display_name")),
                )
            )
        unknown = self.env["sign.oca.role"].browse(used - set(signers.role_id.ids))
        if unknown:
            raise ValidationError(
                _(
                    "There are fields for %(roles)s, but no such signer.",
                    roles=", ".join(unknown.mapped("name")),
                )
            )
        for signer in signers:
            if not (signer.pan_extra_auth or signer.role_id.pan_extra_auth):
                continue
            if problem := signer._pan_auth()._pan_problem(signer):
                raise UserError(problem)
        if self._pan_is_expired():
            raise ValidationError(_("Valid until is in the past."))
        if changed := self._pan_record_changed():
            raise UserError(changed)
        pdf = self._pan_document()
        pages = pdf_pages.checked_page_count(self.env, pdf)
        self._pan_check_documents()
        if any(item["page"] > pages for item in self.signatory_data.values()):
            raise ValidationError(
                _("A field is on a page the document does not have. Place it again.")
            )
        self._pan_check_sizes(pdf_pages.sheets(pdf))
        pdf_pages.check_writable(
            self.env, pdf, {item["page"] for item in self.signatory_data.values()}
        )

    def action_send(self, sign_now=False, message=""):
        self.check_access("write")
        for record in self:
            if record.state != "1_draft":
                continue
            source = record._pan_source_record()
            if source:
                source = source.with_env(self.env)
                source.check_access("read")
            record.sudo()._pan_check_sendable()
            record._pan_keep_files()
            if source and record.sudo().pan_replaces_open:
                self._pan_open_prints(source).cancel()
            record._set_action_log("validate")
            record._pan_fill_in()
            vals = {
                "state": "0_sent",
                "pan_managed": True,
                "pan_posts_on_record": bool(source) and record._pan_may_post(source),
                "pan_last_sent": fields.Datetime.now(),
                "pan_scheduled_by": False,
                "pan_scheduled_on": False,
                "pan_original_hash": pdf_pages.sha256(record._pan_document()),
                "pan_original_pdf": base64.b64encode(record._pan_document()),
                "pan_original_kept": True,
                "pan_data_hash": pdf_pages.sha256(record._pan_document()),
            }
            if message:
                vals["pan_message"] = message
            record.sudo().write(vals)
            record._pan_log_files()
            # Who has a login finds the link in the portal, before their turn as well.
            for signer in record.sudo().signer_ids:
                signer._portal_ensure_token()
                # What the role asks for cannot be left out by who sends.
                if not signer.pan_extra_auth:
                    signer.pan_extra_auth = signer.role_id.pan_extra_auth
                if signer.pan_extra_auth:
                    signer._pan_auth()._pan_prepare(signer)
            signers = asked = record._pan_unsigned()
            for signer in signers.sudo():
                signer.pan_email = signer.partner_id.email
            if record.pan_in_person:
                # Asked on the device they are handed.
                signers = signers.browse()
            elif sign_now:
                signers = signers.filtered(
                    lambda s: s.partner_id != self.env.user.partner_id
                )
            record._pan_invite(signers, INVITE, "pan_sent")
            if source and hasattr(source, "_pan_sign_sent"):
                source._pan_sign_sent(record)
            thread = record._pan_thread()
            if source and hasattr(thread, "message_post"):
                names = ", ".join(asked.sudo().mapped("partner_id.display_name"))
                _ = self.env._
                thread.message_post(
                    body=_(
                        "%(document)s is signed in person by %(signers)s.",
                        document=record.name,
                        signers=names,
                    )
                    if record.pan_in_person
                    else _(
                        "Sent %(document)s for signature to %(signers)s.",
                        document=record.name,
                        signers=names,
                    ),
                    subtype_xmlid="mail.mt_note",
                )

    def action_send_signed_request(self):
        # Sign Pro sends its own copy, with the audit trail, once all have signed.
        for record in self.filtered(lambda r: not r.pan_managed):
            super(SignOcaRequest, record).action_send_signed_request()

    def action_pan_remind(self):
        self.check_access("write")
        for record in self.filtered(lambda r: r.pan_managed and r.state == "0_sent"):
            record._pan_remind()

    def action_pan_send_again(self):
        """Invite the signers once more whose last mail did not arrive."""
        self.check_access("write")
        for record in self.filtered(lambda r: r.pan_managed and r.state == "0_sent"):
            failed = record.signer_ids.filtered("pan_mail_problem")
            if not failed:
                continue
            if record._pan_is_expired():
                raise UserError(self.env._("Valid until is in the past."))
            if stopped := record._pan_stopped():
                raise UserError(f"{record.name}: {stopped}")
            # Or a retry of the mail queue later on asks them twice.
            self.env["mail.mail"].sudo().search(
                [
                    ("mail_message_id", "in", failed.sudo().pan_last_mail_id.ids),
                    ("state", "=", "exception"),
                ]
            ).cancel()
            record._pan_invite(failed, INVITE, "pan_sent")
            record.sudo().pan_last_sent = fields.Datetime.now()

    def _pan_remind(self):
        self.ensure_one()
        unsigned = self._pan_unsigned()
        if not unsigned:
            return
        if stopped := self._pan_stopped():
            raise UserError(f"{self.name}: {stopped}")
        self._pan_invite(
            unsigned, "pan_sign.mail_template_sign_reminder", "pan_reminder"
        )
        self.sudo().write(
            {
                "pan_reminder_count": self.pan_reminder_count + 1,
                "pan_last_sent": fields.Datetime.now(),
            }
        )

    @api.model
    def fields_get(self, allfields=None, attributes=None):
        """A request is a draft before it is sent: sign_oca has them the other way
        round, and the status bar follows that."""
        result = super().fields_get(allfields, attributes)
        states = result.get("state", {}).get("selection")
        if states:
            states.sort(key=lambda state: state[0] != "1_draft")
        return result

    @api.model
    def _cron_pan_sign_reminders(self):
        """Remind who has not signed, and close what is past its last day."""
        due = self.search(
            [
                ("pan_managed", "=", True),
                ("state", "=", "0_sent"),
                "|",
                ("pan_reminder_days", ">", 0),
                ("pan_valid_until", "!=", False),
            ]
        )
        for record in one_by_one(due):
            try:
                with self.env.cr.savepoint():
                    record._pan_follow_up()
            except Exception:
                # One request that fails must not stop the others.
                _logger.exception("Sign request %s: no reminder sent", record.id)

    def _pan_follow_up(self):
        self.ensure_one()
        if self._pan_is_expired():
            self.state = "3_cancel"
            self._set_action_log("pan_expired")
            _ = self._pan_for_sender().env._
            self._pan_tell_sender(
                _("Expired: %s", self.name),
                _(
                    "%(document)s was not signed by everyone in time.",
                    document=self.name,
                ),
            )
            return
        if (
            self.pan_reminder_days <= 0
            or self.pan_reminder_count >= self.pan_reminder_max
        ):
            return
        record = self._pan_source_record()
        if hasattr(record, "_pan_sign_reminds") and not record._pan_sign_reminds():
            return
        if self._pan_stopped():
            return
        next_one = timedelta(days=self.pan_reminder_days)
        if self.pan_last_sent and self.pan_last_sent + next_one > fields.Datetime.now():
            return
        self._pan_remind()
