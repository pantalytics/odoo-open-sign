from odoo import api, fields, models

from . import languages


class PanSignMixin(models.AbstractModel):
    """Inherit this on any model to send its records for signature.

    It gives the record a count of its signature requests, an action that
    opens the send wizard and one that lists the requests. A bridge module
    (``pan_sign_sale`` for quotations) adds the buttons to the form.
    """

    _name = "pan.sign.mixin"
    _description = "Send for signature"

    pan_sign_request_count = fields.Integer(
        string="Signatures", compute="_compute_pan_sign_request_count"
    )

    def _pan_sign_requests(self):
        self.ensure_one()
        return (
            self.env["sign.oca.request"]
            .with_context(active_test=False)
            .search([("record_ref", "=", f"{self._name},{self.id}")])
        )

    def _compute_pan_sign_request_count(self):
        for record in self:
            record.pan_sign_request_count = (
                len(record._pan_sign_requests()) if record.id else 0
            )

    def _pan_sign_default_report(self):
        """The report sent for signature when the sender picks nothing else."""
        return self.env["ir.actions.report"].search(
            [
                ("model", "=", self._name),
                ("report_type", "=", "qweb-pdf"),
                ("binding_model_id", "!=", False),
            ],
            limit=1,
        )

    def _pan_sign_default_signers(self):
        self.ensure_one()
        partner = self["partner_id"] if "partner_id" in self._fields else False
        return partner or self.env["res.partner"]

    def _pan_sign_digest(self):
        """What the printed record says, to notice that it changed after it was sent.
        False: nobody is told."""
        return False

    def _pan_sign_changed(self, digest):
        """Whether the record says something else than when ``digest`` was taken."""
        return bool(digest) and digest != self._pan_sign_digest()

    def _pan_sign_changed_text(self):
        """What a signer reads instead of the document when the record changed."""
        return self.env._("This document changed. Ask for a new one.")

    def _pan_sign_replaces_open(self):
        """Whether sending again takes the place of a request that is still open."""
        return False

    def _pan_sign_reminds(self):
        """Whether signers of an open request about this record still get reminders."""
        return True

    def _pan_sign_sent(self, request):
        """The record itself was sent for signature. A bridge module writes that down."""

    def _pan_sign_for_sender(self):
        """In the language of who sent it last, for what is noted for them here."""
        self.ensure_one()
        last = self.sudo()._pan_sign_requests().sorted("id")[-1:]
        return self.with_context(
            lang=languages.reads(self.env, last.user_id.partner_id, last.company_id)
        )

    def _pan_sign_cancel_open(self, reason):
        """Nobody signs for a record that is cancelled or gone."""
        for record in self:
            requests = record.sudo()._pan_sign_requests()
            for request in requests.filtered(
                lambda r: r.state in ("0_sent", "1_draft")
            ):
                request._pan_cancel_for(record, reason)

    @api.ondelete(at_uninstall=False)
    def _unlink_pan_sign_cancel(self):
        for record in self:
            words = record._pan_sign_for_sender().env
            record._pan_sign_cancel_open(
                words._("%(record)s was deleted.", record=record.display_name)
            )

    def action_pan_sign_send(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Send for signature"),
            "res_model": "pan.sign.send",
            "view_mode": "form",
            "target": "new",
            "context": {"active_model": self._name, "active_id": self.id},
        }

    def action_pan_sign_view(self):
        self.ensure_one()
        requests = self._pan_sign_requests()
        action = {
            "type": "ir.actions.act_window",
            "name": self.env._("Signatures"),
            "res_model": "sign.oca.request",
            "domain": [("id", "in", requests.ids)],
            "view_mode": "list,form",
            "context": {"create": False},
        }
        if len(requests) == 1:
            action.update(view_mode="form", res_id=requests.id)
        return action
