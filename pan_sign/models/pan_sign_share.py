import logging
import secrets
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request as http_request
from odoo.orm.models import NO_ACCESS

from . import pdf_pages
from .mail_address import mail_address

_logger = logging.getLogger(__name__)

# What its maker may change. The rest says who asks for a signature, and on what.
OPEN_FIELDS = {"max_copies", "stopped", "valid_until"}
MAX_NAME = 100
# What a read only field can have of somebody who only typed a name and an address.
KNOWN_OF_A_VISITOR = {"name", "display_name", "email", pdf_pages.DATE}
# A copy that nobody signs closes by itself, also when the template has no last day.
VALID_DAYS = 14
# Mails that go out because somebody typed an address on a public page.
MAILS_PER_ADDRESS_A_DAY = 3
MAILS_PER_IP_AN_HOUR = 20


class PanSignShare(models.Model):
    """A page where anyone who has the link asks for their own copy of a template.

    Nobody signs there. The copy is sent as any other request: the link to sign goes to
    the address that was typed, so a signature proves what it proves everywhere else."""

    _name = "pan.sign.share"
    _inherit = "pan.sign.closed"
    _description = "Public link of a sign template"
    _order = "id desc"

    template_id = fields.Many2one(
        "sign.oca.template", string="Template", index=True, ondelete="set null"
    )
    user_id = fields.Many2one(
        "res.users",
        string="Sender",
        required=True,
        readonly=True,
        default=lambda self: self.env.user,
        help="The requests made on this link are from this user.",
    )
    company_id = fields.Many2one(
        "res.company",
        required=True,
        readonly=True,
        default=lambda self: self.env.company,
    )
    access_token = fields.Char(
        required=True,
        copy=False,
        groups=NO_ACCESS,
        default=lambda self: secrets.token_urlsafe(24),
    )
    url = fields.Char(string="Link", compute="_compute_url", compute_sudo=True)
    valid_until = fields.Date(
        string="Valid until", help="Nobody can ask for a copy after this day."
    )
    max_copies = fields.Integer(string="At most (copies)", default=100, required=True)
    copies = fields.Integer(readonly=True, copy=False)
    stopped = fields.Boolean(copy=False)
    state = fields.Selection(
        [
            ("open", "Open"),
            ("stopped", "Stopped"),
            ("expired", "Expired"),
            ("full", "All copies used"),
        ],
        compute="_compute_state",
        string="Status",
    )

    _max_copies = models.Constraint(
        "CHECK (max_copies > 0)", "A link needs a highest number of copies."
    )

    @api.depends("access_token", "user_id")
    @api.depends_context("uid")
    def _compute_url(self):
        """Who answers for the template sees that there is a link, not the link."""
        user = self.env.user
        every = user.has_group("sign_oca.sign_oca_group_manager")
        for share in self:
            path = f"/pan_sign/share/{share.id}/{share.access_token}"
            shown = share.id and (every or share.user_id == user)
            share.url = share.get_base_url() + path if shown else False

    @api.depends(
        "stopped",
        "valid_until",
        "copies",
        "max_copies",
        "company_id",
        "template_id.active",
        "template_id.pan_group_ids",
        "template_id.pan_user_id",
        "template_id.pan_user_ids",
        "user_id.active",
        "user_id.company_ids",
        "user_id.group_ids",
    )
    def _compute_state(self):
        for share in self:
            here = share.with_context(tz=share.sudo().user_id.tz)
            today = fields.Date.context_today(here)
            if share.stopped or not share.sudo()._pan_maker_may_send():
                share.state = "stopped"
            elif share.valid_until and share.valid_until < today:
                share.state = "expired"
            elif share.copies >= share.max_copies:
                share.state = "full"
            else:
                share.state = "open"

    def _pan_maker_may_send(self):
        """Whether its maker could still send this template themselves."""
        self.ensure_one()
        user, company, template = self.user_id, self.company_id, self.template_id
        return (
            template.active
            and user.active
            and company in user.company_ids
            and template.with_user(user)
            .with_context(allowed_company_ids=company.ids)
            .has_access("read")
        )

    def _compute_display_name(self):
        for share in self:
            share.display_name = share.sudo().template_id.name or share.env._("Link")

    # -- what a user may change ------------------------------------------

    def _pan_closed_fields(self):
        return self._fields.keys() - OPEN_FIELDS - {"template_id"}

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(
            vals.keys() - OPEN_FIELDS - {"template_id"} for vals in vals_list
        ):
            raise AccessError(self.env._("A new link starts with its template only."))
        shares = super().create(vals_list)
        for share in shares:
            # Who may change the template may give it away.
            share.template_id.check_access("write")
            share._check_template()
        return shares

    def write(self, vals):
        if not self.env.su and vals.keys() - OPEN_FIELDS:
            raise AccessError(
                self.env._("Of a link, only its end can change. Make a new one.")
            )
        if not self.env.su and any(
            share.stopped and not vals.get("stopped", True) for share in self
        ):
            # Or its maker undoes what the responsible of the template did.
            raise AccessError(
                self.env._("Of a link, only its end can change. Make a new one.")
            )
        manager = self.env.su or self.env.user.has_group(
            "sign_oca.sign_oca_group_manager"
        )
        if (
            not manager
            and any(share.sudo().user_id != self.env.user for share in self)
            and vals.keys() - {"stopped"}
        ):
            raise AccessError(self.env._("You can only stop a link of somebody else."))
        return super().write(vals)

    def action_open(self):
        """The window of this link. Its button for a new one saves first, and then shows
        the link that is there."""
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Public link"),
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def _check_template(self):
        """One signer: the visitor."""
        self.ensure_one()
        _ = self.env._
        template = self.template_id
        if not template:
            raise ValidationError(_("Pick the template to share."))
        roles = template.item_ids.role_id
        if len(roles) != 1 or not all(template.item_ids.mapped("role_id")):
            raise UserError(
                _("Only a template with fields for exactly one signer can be shared.")
            )
        if roles.sudo().pan_extra_auth:
            raise UserError(
                _(
                    "%(role)s has an extra step. Nobody knows who opens a public link, so it cannot be done there.",
                    role=roles.name,
                )
            )

        for item in template.sudo().item_ids.filtered("pan_read_only"):
            field = item.field_id
            path = field.pan_path if field.pan_link == "signer" else field.default_value
            if field.pan_link == "record" or path not in KNOWN_OF_A_VISITOR:
                raise UserError(
                    _(
                        "%(name)s is read only and filled in from Odoo. Nobody knows who opens a public link, so let the signer fill it in.",
                        name=field.name,
                    )
                )

    def action_stop(self):
        self.write({"stopped": True})

    # -- somebody asks for a copy ------------------------------------------

    def _pan_ask(self, name, email):
        """Send a copy to who typed this name and address. Returns what is wrong, in
        words for the visitor, or False."""
        self.ensure_one()
        _ = self.env._
        share = self.sudo()
        name = " ".join(str(name or "").split())
        address = mail_address(str(email or "")[:254])
        if share.state != "open":
            return _("This link is not in use any more.")
        if not name or len(name) > MAX_NAME:
            return _("Fill in your name.")
        if not address:
            return _("Fill in one valid email address.")
        # Two at the same time: the second one waits here and then starts over, so that
        # it counts the first.
        self.env.cr.execute(
            "UPDATE pan_sign_share SET copies = copies WHERE id = %s", [share.id]
        )
        share._check_template()
        if problem := share._pan_too_many(address):
            return problem
        request = share._pan_open_copy(name, address)
        if request:
            request._pan_invite(
                request.signer_ids, "pan_sign.mail_template_sign_invite", "pan_sent"
            )
            return False
        share.copies += 1
        request = (
            self.env["sign.oca.request"].sudo().create(self._pan_vals(name, address))
        )
        request._set_action_log(
            "pan_shared", signer_id=request.signer_ids.id, pan_note=f"{name}, {address}"
        )
        request.action_send()
        return False

    def _pan_too_many(self, address):
        """A public page must not be a way to fill somebody's mailbox."""
        Log = self.env["sign.oca.request.log"].sudo()
        now = fields.Datetime.now()
        sent = [("action", "=", "pan_sent"), ("request_id.pan_share_id", "!=", False)]
        to_address = Log.search_count(
            [
                *sent,
                ("date", ">", now - timedelta(days=1)),
                ("signer_id.partner_id.email_normalized", "=", address),
            ]
        )
        if to_address >= MAILS_PER_ADDRESS_A_DAY:
            return self.env._(
                "This address already got a link today. Look in your mail, or try again tomorrow."
            )
        if http_request and hasattr(http_request, "httprequest"):
            from_here = Log.search_count(
                [
                    *sent,
                    ("date", ">", now - timedelta(hours=1)),
                    ("ip", "=", http_request.httprequest.remote_addr),
                ]
            )
            if from_here >= MAILS_PER_IP_AN_HOUR:
                return self.env._("Too many requests. Try again in an hour.")
        return False

    def _pan_open_copy(self, name, address):
        """The copy this person asked for before and did not sign: they lost the mail."""
        requests = self.env["sign.oca.request"].sudo()
        found = requests.search(
            [
                ("pan_share_id", "=", self.id),
                ("state", "=", "0_sent"),
                ("signer_ids.partner_id.email_normalized", "=", address),
            ]
        )
        return found.filtered(
            lambda r: (
                r.signer_ids.pan_typed_name == name and r.signer_ids._pan_is_open()
            )
        )[:1]

    def _pan_contact(self, name, address):
        """The contact with this name and address, or a new one. A new contact is called
        by its address until it signs: what somebody typed here goes in no mail."""
        Partner = self.env["res.partner"].sudo()
        company = self.company_id
        known = Partner.search(
            [
                ("email_normalized", "=", address),
                (
                    "name",
                    "=ilike",
                    name.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_"),
                ),
                ("company_id", "in", (False, company.id)),
            ],
            limit=1,
        )
        return known or Partner.create(
            {
                "name": address,
                "email": address,
                "lang": self.env.lang,
                "company_id": company.id,
            }
        )

    def _pan_vals(self, name, address):
        template = self.sudo().template_id.with_context(bin_size=False)
        here = self.with_context(tz=self.user_id.tz or "UTC")
        last_day = fields.Date.context_today(here) + timedelta(days=VALID_DAYS)
        return {
            "name": template.name,
            "template_id": template.id,
            "data": template.data,
            "ask_location": template.ask_location,
            "signatory_data": template._get_signatory_data(),
            "user_id": self.user_id.id,
            "company_id": self.company_id.id,
            "pan_message": template.pan_message,
            "pan_valid_until": last_day,
            **template._pan_request_vals(sender=self.user_id),
            "pan_share_id": self.id,
            # They asked themselves, or somebody else did in their name.
            "pan_reminder_days": 0,
            "signer_ids": [
                fields.Command.create(
                    {
                        "partner_id": self._pan_contact(name, address).id,
                        "role_id": template.item_ids.role_id.id,
                        "pan_typed_name": name,
                    }
                )
            ],
        }


class SignOcaTemplate(models.Model):
    _inherit = "sign.oca.template"

    pan_share_ids = fields.One2many(
        "pan.sign.share", "template_id", string="Public links"
    )

    def action_pan_share(self):
        """The link of this user that is open, or a new one."""
        self.ensure_one()
        shares = self.env["pan.sign.share"].search(
            [("template_id", "=", self.id), ("user_id", "=", self.env.uid)]
        )
        share = shares.filtered(
            lambda s: s.state == "open" and s.company_id == self.env.company
        )[:1]
        if share:
            return share.action_open()
        # Nothing is open before the user says so in the window.
        self.check_access("write")
        new = shares.browse()
        new.new({"template_id": self.id})._check_template()
        return {**new.action_open(), "context": {"default_template_id": self.id}}


class SignOcaRequest(models.Model):
    _inherit = "sign.oca.request"

    def _pan_share_mail_text(self, signer):
        """The mail with the link for an address that was typed on a public page. It has
        nothing in it that the visitor typed."""
        lang = signer.sudo().partner_id.lang or self.env.lang
        request = self.with_context(lang=lang).sudo()
        _ = request.env._
        body = request.env["ir.qweb"]._render(
            "pan_sign.mail_share",
            {
                "request": request,
                "link": signer.get_base_url() + signer.sudo().access_url,
            },
            minimal_qcontext=True,
        )
        return _("Your link to sign: %s", request.name), body


class SignOcaRequestSigner(models.Model):
    _inherit = "sign.oca.request.signer"

    pan_typed_name = fields.Char(
        string="Name typed",
        readonly=True,
        copy=False,
        help="By the visitor of a public link. Nobody checked it.",
    )

    def _pan_is_unknown(self):
        """Somebody typed this address on a public page, and nobody signed yet."""
        self.ensure_one()
        return bool(self.pan_typed_name and not self.signed_on)

    def _pan_take_typed_name(self):
        """They signed from their own mailbox: the contact gets the name they gave."""
        self.ensure_one()
        partner = self.partner_id
        if self.pan_typed_name and partner.name == partner.email:
            partner.name = self.pan_typed_name
