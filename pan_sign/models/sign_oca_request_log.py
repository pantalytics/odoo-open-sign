from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError
from odoo.http import request as http_request
from odoo.orm.models import NO_ACCESS

from .own_context import own


def keep(records):
    """On uninstall: the events stay in the log, under the name they were stored with."""


# About who a mail went to, by whoever sent it.
SENT = ("pan_sent", "pan_reminder")
# About a signer as well, and done by whoever sent the request.
BY_SENDER = (*SENT, "pan_in_person", "pan_replaced")


class SignOcaRequestLog(models.Model):
    """What happened to a request. Events are added by the module, never changed."""

    _name = "sign.oca.request.log"
    _inherit = ["sign.oca.request.log", "pan.sign.closed"]
    _order = "date, id"

    action = fields.Selection(
        selection_add=[
            ("pan_sent", "Invitation sent"),
            ("pan_reminder", "Reminder sent"),
            ("pan_completed", "Completed"),
            ("pan_saved", "Filled in"),
            ("pan_changed", "Changed"),
            ("pan_refused", "Refused"),
            ("pan_expired", "Expired"),
            ("pan_scheduled", "Scheduled"),
            ("pan_unscheduled", "Schedule cancelled"),
            ("pan_not_sent", "Not sent"),
            ("pan_attachment", "Attachment sent along"),
            ("pan_copy", "Copy sent"),
            ("pan_in_person", "Device handed over"),
            ("pan_replaced", "Signer replaced"),
            ("pan_shared", "Asked for on a public link"),
        ],
        ondelete={
            "pan_sent": keep,
            "pan_reminder": keep,
            "pan_completed": keep,
            "pan_saved": keep,
            "pan_changed": keep,
            "pan_refused": keep,
            "pan_expired": keep,
            "pan_scheduled": keep,
            "pan_unscheduled": keep,
            "pan_not_sent": keep,
            "pan_attachment": keep,
            "pan_copy": keep,
            "pan_in_person": keep,
            "pan_replaced": keep,
            "pan_shared": keep,
        },
    )
    uid = fields.Many2one(ondelete="restrict")
    access_token = fields.Char(groups=NO_ACCESS)
    pan_note = fields.Char(string="Details")
    pan_user_agent = fields.Char(string="Browser")
    pan_latitude = fields.Float(string="Latitude", digits=(10, 7))
    pan_longitude = fields.Float(string="Longitude", digits=(10, 7))
    pan_hash = fields.Char(
        string="Hash",
        help="The hash the Sign app used before kept with this event.",
    )

    def _pan_closed_fields(self):
        return self._fields.keys()

    def _pan_check_append_only(self):
        if not self.env.su:
            raise AccessError(
                self.env._("The log of a signature request cannot be changed.")
            )

    @api.model_create_multi
    def create(self, vals_list):
        self._pan_check_append_only()
        if http_request and hasattr(http_request, "httprequest"):
            agent = (http_request.httprequest.user_agent.string or "")[:255]
            for vals in vals_list:
                by_odoo = own(self.env, "pan_by_odoo")
                vals.setdefault("pan_user_agent", False if by_odoo else agent)
                # The signing link runs as superuser: write down who was logged in.
                if (
                    vals.get("signer_id")
                    and vals.get("action") not in SENT
                    and self.env.uid == SUPERUSER_ID
                ):
                    signer = self.env["sign.oca.request.signer"].browse(
                        vals["signer_id"]
                    )
                    vals.setdefault("partner_id", signer.partner_id.id)
                    vals.setdefault(
                        "uid",
                        http_request.session.uid or self.env.ref("base.public_user").id,
                    )
        return super().create(vals_list)

    def write(self, vals):
        self._pan_check_append_only()
        return super().write(vals)

    def unlink(self):
        self._pan_check_append_only()
        return super().unlink()

    def _pan_note_on_paper(self):
        """The details as every signer reads them in the audit trail."""
        self.ensure_one()
        return self.pan_note

    def _pan_who(self):
        """The signer or user of an event, and the login when that is someone else's."""
        self.ensure_one()
        if self.action in BY_SENDER:
            return self.partner_id.name or ""
        partner = self.signer_id.partner_id or self.partner_id
        name = partner.name or ""
        user = self.uid
        if (
            self.signer_id
            and user.id != SUPERUSER_ID
            and not user._is_public()
            and user.partner_id != partner
        ):
            return self.env._(
                "%(name)s (logged in as %(user)s)", name=name, user=user.name
            )
        return name
