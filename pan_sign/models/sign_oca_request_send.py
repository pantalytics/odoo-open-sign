"""How a request leaves: when, with what, to whom next to the signers, and in person."""

import logging
import uuid
from datetime import timedelta
from urllib.parse import urlsplit

import psycopg2
from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.orm.models import NO_ACCESS
from odoo.tools import consteq

from . import languages, pdf_pages
from .mail_address import mail_address
from .own_context import Own, own
from .sign_oca_request import INVITE, one_by_one

_logger = logging.getLogger(__name__)

SCHEDULE_CRON = "pan_sign.ir_cron_sign_scheduled"
COPY = "pan_sign.mail_template_sign_copy"
# How long a device that was handed over can show the document.
IN_PERSON = timedelta(hours=1)


def check_https(env, url):
    """A link in a mail or on a page of ours goes to a safe address only."""
    if not url:
        return
    try:
        parts = urlsplit(url)
        fine = parts.scheme == "https" and parts.hostname and not parts.username
    except ValueError:
        fine = False
    if not fine or any(c.isspace() or c in "\"'<>\\" for c in url):
        raise ValidationError(env._("The link has to start with https://."))


class SignOcaRequest(models.Model):
    _inherit = "sign.oca.request"

    # Who was replaced is in the log, and does not sign any more.
    signer_ids = fields.One2many(domain=[("pan_replaced_on", "=", False)])
    pan_cc_ids = fields.Many2many(
        "res.partner",
        "pan_sign_request_cc_rel",
        "request_id",
        "partner_id",
        string="Copy to",
        help="They get the signed document once everyone has signed.",
    )
    pan_attachment_ids = fields.Many2many(
        "ir.attachment",
        "pan_sign_request_attachment_rel",
        "request_id",
        "attachment_id",
        string="Attachments",
        copy=False,
        help="Go along with the invitation. They are not part of what is signed.",
    )
    pan_scheduled_on = fields.Datetime(
        string="Scheduled for", copy=False, readonly=True, index="btree_not_null"
    )
    pan_scheduled_by = fields.Many2one(
        "res.users", string="Scheduled by", copy=False, readonly=True
    )
    pan_may_replace = fields.Boolean(
        string="Signers may be replaced",
        help="Whoever sent it can ask somebody else, or at another address, instead of a signer who has not signed.",
    )
    pan_in_person = fields.Boolean(
        string="Sign in person",
        help="The signers sign one after another on the device of whoever sends it. Nobody is mailed a link when it is sent.",
    )
    pan_redirect_url = fields.Char(
        string="Link after signing", help="Shown to the signer after signing."
    )
    pan_batch = fields.Char(
        string="Sent together", copy=False, readonly=True, index="btree_not_null"
    )
    # With those who were: following a request gives them no more than signing does.
    pan_all_signer_ids = fields.One2many(
        "sign.oca.request.signer",
        "request_id",
        string="Signers so far",
        copy=False,
        readonly=True,
    )
    pan_is_sender = fields.Boolean(compute="_compute_pan_is_sender")

    @api.depends_context("uid")
    @api.depends("user_id")
    def _compute_pan_is_sender(self):
        for request in self:
            request.pan_is_sender = request.user_id == self.env.user

    @api.constrains("pan_redirect_url")
    def _check_pan_redirect_url(self):
        for request in self:
            check_https(self.env, request.pan_redirect_url)

    # -- fixed while it waits to be sent ------------------------------------

    def _pan_check_not_scheduled(self):
        if not self.env.su and any(self.sudo().mapped("pan_scheduled_on")):
            raise UserError(
                self.env._("This request is scheduled. Cancel the schedule first.")
            )

    def _pan_check_unlocked(self):
        if not self.env.su and any(r.state != "1_draft" for r in self.sudo()):
            raise UserError(self.env._("A sent request can no longer change."))
        self._pan_check_not_scheduled()

    # The editor does not use write() for these alone, but asks this first.
    def _ensure_draft(self):
        self._pan_check_not_scheduled()
        return super()._ensure_draft()

    # -- schedule ----------------------------------------------------------

    def _pan_schedule(self, moment, message=""):
        """It leaves at this moment, sent by the cron as whoever schedules it now.
        Checked now, so they hear what is wrong while they are here, and again when it
        leaves."""
        self.ensure_one()
        self.check_access("write")
        self._pan_check_unlocked()
        _ = self.env._
        moment = fields.Datetime.to_datetime(moment)
        if moment <= fields.Datetime.now():
            raise UserError(_("Pick a moment in the future."))
        if self.pan_in_person:
            raise UserError(_("Signing in person cannot be scheduled."))
        sender = self.sudo().user_id
        here = fields.Datetime.context_timestamp(
            self.with_context(tz=sender.tz or "UTC"), moment
        )
        if self.pan_valid_until and self.pan_valid_until < here.date():
            raise UserError(_("Valid until is before the day it is sent."))
        cron = self.env.ref(SCHEDULE_CRON, raise_if_not_found=False)
        if not cron or not cron.sudo().active:
            raise UserError(_("Scheduled sending is switched off in this Odoo."))
        source = self._pan_source_record()
        if source:
            source.with_env(self.env).check_access("read")
        self.sudo()._pan_check_sendable()
        self._pan_keep_files()
        # Code of a cron has no user of its own.
        by = self.env.user if self.env.user.active else sender
        vals = {"pan_scheduled_on": moment, "pan_scheduled_by": by.id}
        if message:
            vals["pan_message"] = message
        self.sudo().write(vals)
        note = f"{fields.Datetime.to_string(moment)} UTC"
        self._set_action_log("pan_scheduled", pan_note=note)
        cron.sudo()._trigger(at=moment)

    def action_pan_schedule(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Schedule"),
            "res_model": "pan.sign.schedule",
            "view_mode": "form",
            "target": "new",
            "context": {"default_request_id": self.id},
        }

    def action_pan_cancel_schedule(self):
        self.check_access("write")
        for request in self.filtered("pan_scheduled_on"):
            request.sudo().write({"pan_scheduled_on": False, "pan_scheduled_by": False})
            request._set_action_log("pan_unscheduled")

    @api.model
    def _cron_pan_sign_scheduled(self):
        due = self.search(
            [
                ("state", "=", "1_draft"),
                ("pan_scheduled_on", "<=", fields.Datetime.now()),
            ],
            order="pan_scheduled_on, id",
        )
        for request in one_by_one(due):
            request._pan_send_scheduled()
        self._pan_send_queue()

    def _pan_send_scheduled(self):
        """As who scheduled it, with the rights they have now, and reading no more than
        its sender may either. What stops it is theirs to read."""
        self.ensure_one()
        if not self.try_lock_for_update():
            return
        by = self.pan_scheduled_by
        words = self._pan_for_sender()
        try:
            with self.env.cr.savepoint():
                if not by.active or not self.user_id.active:
                    raise UserError(words.env._("Whoever sent it has no login."))
                self.with_user(by).with_company(self.company_id).with_context(
                    lang=words.env.lang,
                    tz=by.tz,
                    pan_queue_mail=True,
                    pan_scheduled=Own(True),
                ).action_send()
            return
        except psycopg2.OperationalError:
            # Somebody has it open at the same moment: the next run tries again.
            _logger.info("Sign request %s: not sent yet", self.id, exc_info=True)
            return
        except UserError as error:
            reason = str(error.args[0])
        except Exception:
            _logger.exception("Sign request %s: not sent", self.id)
            reason = words.env._("Something went wrong. Try to send it yourself.")
        self.env.invalidate_all()
        self.write({"pan_scheduled_on": False, "pan_scheduled_by": False})
        self._set_action_log("pan_not_sent", pan_note=reason)
        self._pan_tell_sender(
            words.env._("Not sent: %s", self.name),
            words.env._(
                "%(document)s was not sent for signature. It is a draft again.",
                document=self.name,
            ),
            reason,
            also=by,
        )

    def _pan_send_queue(self):
        """Mails that were not sent one by one go out with Odoo's own queue, now."""
        queue = self.env.ref(
            "mail.ir_cron_mail_scheduler_action", raise_if_not_found=False
        )
        if queue:
            queue.sudo()._trigger()

    # -- what goes along -----------------------------------------------------

    def _pan_check_files(self):
        """Whoever puts a file here has to be able to read it: it is mailed."""
        for request in self:
            files = request.sudo().pan_attachment_ids
            if not self.env.su:
                files.sudo(False).check_access("read")
            if any(file.type != "binary" for file in files):
                raise UserError(self.env._("Attach files, not links."))

    def _pan_keep_files(self):
        """The request gets its own copy, which nobody changes once it was sent."""
        self.ensure_one()
        self._pan_check_files()
        mine = self.env["ir.attachment"]
        for file in self.pan_attachment_ids.sorted("id"):
            if file.res_model != self._name or file.res_id != self.id or file.res_field:
                file = file.sudo().create(
                    {
                        "name": file.name,
                        "raw": file.raw,
                        "mimetype": file.mimetype,
                        "res_model": self._name,
                        "res_id": self.id,
                    }
                )
            mine |= file.sudo(False)
        if mine != self.pan_attachment_ids:
            self.sudo().pan_attachment_ids = mine

    def _pan_log_files(self):
        self.ensure_one()
        for file in self.sudo().pan_attachment_ids.sorted("id"):
            note = f"{file.name}, SHA-256 {pdf_pages.sha256(file.raw or b'')}"
            self._set_action_log("pan_attachment", pan_note=note)

    def _pan_check_copies(self):
        """A copy that goes nowhere is told to the sender now."""
        self.ensure_one()
        lost = self.pan_cc_ids.filtered(lambda p: not p.email or not p.active)
        if lost:
            raise UserError(
                self.env._(
                    "These contacts cannot get a copy, they are archived or have no email address: %(names)s",
                    names=", ".join(lost.mapped("display_name")),
                )
            )

    def _pan_send_copies(self, attachment):
        """The signed document for who is in copy and does not get it anyway."""
        self.ensure_one()
        request = self.sudo()
        template = self.env.ref(COPY, raise_if_not_found=False)
        thread = self._pan_thread()
        author = request.user_id.partner_id
        for reader in request.pan_cc_ids - request.signer_ids.partner_id - author:
            if not reader.active or not reader.email:
                continue
            lang = languages.reads(self.env, reader, request.company_id)
            subject = body = self.name
            if template:
                render = template.sudo().with_context(pan_reader=reader.name)
                subject, body = (
                    render._render_field(part, self.ids, set_lang=lang)[self.id]
                    for part in ("subject", "body_html")
                )
            self.env["mail.thread"].sudo().message_notify(
                model=thread._name,
                res_id=thread.id,
                partner_ids=reader.ids,
                subject=subject,
                body=body,
                author_id=author.id,
                email_from=author.email_formatted or self.company_id.email_formatted,
                subtype_xmlid="mail.mt_comment",
                email_layout_xmlid="mail.mail_notification_light",
                mail_auto_delete=False,
                attachment_ids=attachment.ids,
            )
            self._set_action_log("pan_copy", pan_note=f"{reader.name} <{reader.email}>")

    def _pan_terms(self, signer):
        """The line about the terms of the company, under its own invitation."""
        lang = languages.reads(self.env, signer.partner_id, self.company_id)
        company = self.sudo().company_id.with_context(lang=lang)
        if not company.pan_sign_terms:
            return Markup()
        text = company.pan_sign_terms_text or ""
        url = company.pan_sign_terms_url
        if not text and not url:
            return Markup()
        words = Markup("<br/>").join(text.strip().splitlines())
        if url:
            title = company.env._("Terms and conditions")
            link = Markup('<a href="%s">%s</a>') % (url, title)
            words = Markup("%s %s") % (words, link) if words else link
        return Markup('<p style="color: #6b7280; font-size: 12px;">%s</p>') % words

    # -- in person ---------------------------------------------------------

    def _pan_may_hand_over(self, user):
        """Whoever sent it, on a request that was made for it."""
        self.ensure_one()
        request = self.sudo()
        return (
            request.pan_in_person
            and request.state == "0_sent"
            and request.user_id == user
            and not user.share
            and user.active
        )

    def _pan_goes_on_here(self):
        """Whether the next signer is waiting next to the one who signs now."""
        self.ensure_one()
        if not self.pan_in_person:
            return False
        by = own(self.env, "pan_in_person_by") or self._pan_visitor()
        return bool(by) and by == self.sudo().user_id

    def action_pan_in_person(self):
        self.ensure_one()
        if not self._pan_may_hand_over(self.env.user):
            raise AccessError(
                self.env._("Only whoever sent this can let it be signed in person.")
            )
        return {
            "type": "ir.actions.act_url",
            "url": f"/pan_sign/in_person/{self.id}",
            "target": "self",
        }

    def _pan_after_send(self, sign_now=False):
        """Where the sender goes after sending from a window."""
        self.ensure_one()
        if self.pan_in_person and self.state == "0_sent":
            return self.action_pan_in_person()
        mine = (
            self.sudo()
            ._pan_unsigned()
            .filtered(lambda s: s.partner_id == self.env.user.partner_id)
        )
        if sign_now and mine:
            return dict(mine[:1].sudo(False).sign(), target="self")
        return None


class SignOcaRequestSigner(models.Model):
    _inherit = "sign.oca.request.signer"

    pan_status = fields.Selection(
        [
            ("draft", "Not sent"),
            ("later", "Not their turn yet"),
            ("waiting", "To sign"),
            ("problem", "Mail did not arrive"),
            ("signed", "Signed"),
            ("refused", "Refused"),
            ("cancelled", "Not signed"),
        ],
        string="Status",
        compute="_compute_pan_status",
        compute_sudo=True,
    )
    pan_replaced_on = fields.Datetime(string="Replaced on", readonly=True, copy=False)
    pan_in_person_by = fields.Many2one(
        "res.users",
        string="Signed in person with",
        readonly=True,
        copy=False,
        ondelete="restrict",
        help="Signed on the device of this user, not with the link in the mail.",
    )
    # A link for the device that is handed over, next to the one in the mail, which the
    # sender never sees. It opens in the browser where this user is logged in only.
    pan_person_token = fields.Char(groups=NO_ACCESS, copy=False)
    pan_person_user_id = fields.Many2one("res.users", groups=NO_ACCESS, copy=False)
    pan_person_until = fields.Datetime(groups=NO_ACCESS, copy=False)

    @api.depends(
        "signed_on",
        "pan_refused_on",
        "pan_mail_problem",
        "request_id.state",
        "request_id.pan_in_order",
        "request_id.signer_ids.signed_on",
    )
    def _compute_pan_status(self):
        for signer in self:
            request = signer.request_id
            if signer.signed_on:
                status = "signed"
            elif signer.pan_refused_on:
                status = "refused"
            elif request.state == "1_draft":
                status = "draft"
            elif request.state != "0_sent" or signer.pan_replaced_on:
                status = "cancelled"
            elif signer.pan_mail_problem:
                status = "problem"
            else:
                status = "waiting" if signer._pan_is_turn() else "later"
            signer.pan_status = status

    # -- the link this visit came in by --------------------------------------

    def _pan_token(self):
        return own(self.env, "pan_person_token") or self.sudo().access_token

    def _pan_url(self):
        return f"/sign_oca/document/{self.id}/{self._pan_token()}"

    def _pan_is_here(self):
        """Whether this visit is on a device that was handed over."""
        return bool(own(self.env, "pan_in_person_by"))

    def _pan_next_here(self):
        """Whether the sender goes on to the next signer on this device."""
        self.ensure_one()
        request = self.request_id
        return (
            request.state == "0_sent"
            and request._pan_goes_on_here()
            and bool(request._pan_unsigned())
        )

    def _pan_with_person(self, token, user):
        """This signer on the device of the user, or nothing: the token is good for an
        hour, and only where that user is logged in."""
        self.ensure_one()
        own_token = self.sudo().pan_person_token
        if (
            not own_token
            or not token
            or not consteq(own_token, token)
            or not user
            or self.sudo().pan_person_user_id != user
            or self.sudo().pan_person_until < fields.Datetime.now()
        ):
            return self.browse()
        return self.with_context(
            pan_person_token=Own(own_token), pan_in_person_by=Own(user)
        )

    def _pan_open_in_person(self, user):
        self.ensure_one()
        signer = self.sudo()
        if not signer.request_id._pan_may_hand_over(user) or not signer._pan_is_open():
            raise UserError(self.env._("This document can no longer be signed."))
        signer.write(
            {
                "pan_person_token": str(uuid.uuid4()),
                "pan_person_user_id": user.id,
                "pan_person_until": fields.Datetime.now() + IN_PERSON,
            }
        )
        signer._set_action_log(
            "pan_in_person",
            uid=user.id,
            partner_id=user.partner_id.id,
            pan_note=signer.partner_id.name,
        )
        return f"/sign_oca/document/{signer.id}/{signer.pan_person_token}"

    def _set_action_log(self, action, **kwargs):
        if by := own(self.env, "pan_in_person_by"):
            words = self.request_id._pan_for_everyone().env
            kwargs.setdefault(
                "pan_note", words._("In person, on the device of %s", by.name)
            )
        return super()._set_action_log(action, **kwargs)

    def _pan_signed_in_person(self):
        """Told at their own address at once: they hear of it when it was not them."""
        by = own(self.env, "pan_in_person_by")
        request = self.request_id
        if not by or request.state == "2_signed":
            return
        lang = languages.reads(self.env, self.partner_id, request.company_id)
        _ = self.with_context(lang=lang).env._
        thread = request._pan_thread()
        self.env["mail.thread"].sudo().message_notify(
            model=thread._name,
            res_id=thread.id,
            partner_ids=self.partner_id.ids,
            subject=_("You signed: %s", request.name),
            body=Markup("<p>%s</p>")
            % _(
                "You signed %(document)s in person, on the device of %(user)s. You get the signed document once everyone has signed. If this was not you, answer this mail.",
                document=request.name,
                user=by.name,
            ),
            author_id=request.user_id.partner_id.id,
            email_from=request.user_id.partner_id.email_formatted
            or request.company_id.email_formatted,
            subtype_xmlid="mail.mt_comment",
            email_layout_xmlid="mail.mail_notification_light",
            mail_auto_delete=False,
        )

    # -- somebody else ------------------------------------------------------

    def _pan_check_replaceable(self):
        self.ensure_one()
        _ = self.env._
        signer = self.sudo()
        request = signer.request_id
        self.request_id.check_access("write")
        if request.user_id != self.env.user:
            raise AccessError(_("Only whoever sent this can replace a signer."))
        # On a public link the one signer is who asked for the copy.
        if not request.pan_may_replace or request.pan_share_id:
            raise UserError(_("The signers of this request are fixed."))
        if (
            request.state != "0_sent"
            or signer.signed_on
            or signer.pan_replaced_on
            or not request.pan_managed
        ):
            raise UserError(_("This signer can no longer be replaced."))
        if request._pan_is_expired():
            raise UserError(_("Valid until is in the past."))
        if stopped := request._pan_stopped():
            raise UserError(f"{request.name}: {stopped}")

    def _pan_stands_in(self):
        """Whether this signer came instead of another. What was offered to that one is
        still kept, because the fields stay as they were sent."""
        self.ensure_one()
        return bool(
            self.sudo().search_count(
                [
                    ("request_id", "=", self.request_id.id),
                    ("role_id", "=", self.role_id.id),
                    ("pan_replaced_on", "!=", False),
                ],
                limit=1,
            )
        )

    def _pan_check_fixed_values(self):
        """A read only value is about the signer it was sent to, and part of what was
        sent. It has to be right for the new one as it is."""
        request = self.request_id.sudo()
        for item in request._pan_asked_items().values():
            if (
                item["role_id"] != self.role_id.id
                or not item.get("pan_read_only")
                or item.get("pan_link") == "record"
                or item.get("default_value") == pdf_pages.DATE
            ):
                continue
            value = request._pan_read(item, self.sudo(), self.env.user)
            if (value or False) != (item.get("pan_value") or False):
                raise UserError(
                    self.env._(
                        "%(name)s is read only and filled in for the first signer. Cancel this request and send a new one.",
                        name=item["name"],
                    )
                )

    def _pan_replace(self, partner):
        """Another contact, or the same one at a new address. The signer who was asked
        stays in the log as they were, with a link that opens nothing."""
        self._pan_check_replaceable()
        partner.check_access("read")
        _ = self.env._
        if not partner.active or not mail_address(partner.email):
            raise UserError(
                _("%s is archived or has no email address.", partner.display_name)
            )
        old = self.sudo()
        request = self.request_id
        old_address = old.pan_email or old.partner_id.email or "-"
        if partner == old.partner_id and partner.email == old_address:
            raise UserError(_("This is the same signer at the same address."))
        if old.pan_extra_auth:
            old._pan_auth()
        new = old.create(
            {
                "request_id": request.id,
                "partner_id": partner.id,
                "role_id": old.role_id.id,
                "pan_sequence": old.pan_sequence,
                "pan_extra_auth": old.pan_extra_auth,
            }
        )
        new.with_env(self.env)._pan_check_fixed_values()
        if new.pan_extra_auth:
            # What the first one had to show, the next one has to show as well.
            method = new._pan_auth()
            if problem := method._pan_problem(new):
                raise UserError(problem)
            method._pan_prepare(new)
        old.write(
            {
                "pan_replaced_on": fields.Datetime.now(),
                "access_token": False,
                "pan_person_token": False,
            }
        )
        old._pan_let_go()
        self.env.flush_all()
        request.invalidate_recordset(["signer_ids", "pan_all_signer_ids"])
        new = new.sudo(False)
        new.sudo()._portal_ensure_token()
        new._set_action_log(
            "pan_replaced",
            pan_note=f"{old.partner_id.name} <{old_address}> > {partner.name} <{partner.email}>",
        )
        if new in request._pan_unsigned():
            new.sudo().pan_email = partner.email
            request._pan_invite(new, INVITE, "pan_sent")
            request.sudo().pan_last_sent = fields.Datetime.now()
        return new

    def _pan_let_go(self):
        """Who was replaced follows the request no longer, and has nothing to sign in
        their inbox."""
        self.ensure_one()
        request, partner = self.request_id, self.partner_id
        if (
            partner != request.user_id.partner_id
            and partner
            not in request.signer_ids.filtered(lambda s: s != self).partner_id
        ):
            request.message_unsubscribe(partner.ids)
        asked = self.env["mail.message"].search(
            [
                ("notification_ids.res_partner_id", "=", partner.id),
                ("body", "like", f'/pan_sign/open/{self.id}"'),
            ]
        )
        for user in partner.user_ids:
            asked.with_user(user).set_message_done()

    def action_pan_replace(self):
        self._pan_check_replaceable()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Replace Signer"),
            "res_model": "pan.sign.replace",
            "view_mode": "form",
            "target": "new",
            "context": {"default_signer_id": self.id},
        }
