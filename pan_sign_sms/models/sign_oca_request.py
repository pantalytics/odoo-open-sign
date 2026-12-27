from odoo import api, fields, models
from odoo.addons.pan_sign.models.sign_oca_request_log import keep
from odoo.exceptions import UserError
from odoo.orm.models import NO_ACCESS

from .pan_sign_auth_sms import masked

EVIDENCE = {
    "pan_sms_code_hash",
    "pan_sms_number",
    "pan_sms_sent_on",
    "pan_sms_tries",
}
EVENTS = ("pan_sms_sent", "pan_sms_confirmed")


class SignOcaRequestSigner(models.Model):
    _inherit = "sign.oca.request.signer"

    pan_sms_number = fields.Char(
        string="Code goes to",
        readonly=True,
        copy=False,
        help="The phone number of the contact when the request was sent.",
    )
    pan_sms_code_hash = fields.Char(copy=False, groups=NO_ACCESS)
    pan_sms_sent_on = fields.Datetime(copy=False, groups=NO_ACCESS)
    pan_sms_tries = fields.Integer(copy=False, groups=NO_ACCESS)

    def _pan_evidence_fields(self):
        return super()._pan_evidence_fields() | EVIDENCE

    def _pan_log_number(self, before):
        name = self._fields["pan_sms_number"]._description_string(self.env)
        number = self.sudo().pan_sms_number
        self._set_action_log("pan_sms_number", pan_note=f"{name}: {before} > {number}")

    def _pan_replace(self, partner):
        """Also for the same contact at a new address the number is read again."""
        before = self.sudo().pan_sms_number
        new = super()._pan_replace(partner)
        if before and before != new.sudo().pan_sms_number:
            new._pan_log_number(before)
        return new

    def action_pan_sms_number(self):
        """The contact has another number now: the code goes there from here on. For who
        may change the request, and in the log."""
        for signer in self:
            signer.request_id.check_access("write")
            own = signer.sudo()
            if (
                own.pan_extra_auth != "sms"
                or own.signed_on
                or own.request_id.state != "0_sent"
            ):
                raise UserError(self.env._("This request is closed."))
            method = own._pan_auth()
            if problem := method._pan_problem(own):
                raise UserError(problem)
            before = own.pan_sms_number
            method._pan_prepare(own)
            if before == own.pan_sms_number:
                continue
            own.pan_sms_code_hash = False
            signer._pan_log_number(before)


class SignOcaRequestLog(models.Model):
    _inherit = "sign.oca.request.log"

    action = fields.Selection(
        selection_add=[
            ("pan_sms_sent", "Code sent by SMS"),
            ("pan_sms_confirmed", "Code by SMS confirmed"),
            ("pan_sms_failed", "Code by SMS not sent"),
            ("pan_sms_number", "Phone number changed"),
        ],
        ondelete={
            "pan_sms_sent": keep,
            "pan_sms_confirmed": keep,
            "pan_sms_failed": keep,
            "pan_sms_number": keep,
        },
    )

    def _pan_note_on_paper(self):
        """Every signer gets the PDF: the number of one is not for the others."""
        note = super()._pan_note_on_paper()
        if self.action in EVENTS:
            return masked(note)
        if self.action == "pan_sms_number" and note:
            label, _colon, numbers = note.rpartition(": ")
            return f"{label}: " + " > ".join(map(masked, numbers.split(" > ")))
        return note


class SignOcaRequest(models.Model):
    _inherit = "sign.oca.request"

    pan_sms_waiting = fields.Boolean(compute="_compute_pan_sms_waiting")

    @api.depends("state", "signer_ids.signed_on", "signer_ids.pan_extra_auth")
    def _compute_pan_sms_waiting(self):
        """Whether a code still goes to somebody."""
        for request in self:
            request.pan_sms_waiting = request.state == "0_sent" and any(
                s.pan_extra_auth == "sms" and not s.signed_on
                for s in request.signer_ids
            )
