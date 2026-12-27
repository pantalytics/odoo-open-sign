from odoo import fields, models


class PanSignOptions(models.AbstractModel):
    """What the windows that send a request have in common."""

    _name = "pan.sign.options"
    _description = "How a request is sent"

    cc_ids = fields.Many2many("res.partner", string="Copy to")
    attachment_ids = fields.Many2many(
        "ir.attachment",
        string="Attachments",
        help="Go along with the invitation. They are not part of what is signed.",
    )
    scheduled_on = fields.Datetime(string="Send on", help="Empty: now.")
    in_person = fields.Boolean(
        string="Sign in person",
        help="The signers sign one after another on this device. Nobody is mailed a link when it is sent.",
    )
    may_replace = fields.Boolean(
        string="Signers may be replaced",
        help="You can ask somebody else, or at another address, instead of a signer who has not signed.",
    )

    def _pan_options(self):
        self.ensure_one()
        return {
            "pan_cc_ids": [(6, 0, self.cc_ids.ids)],
            "pan_attachment_ids": [(6, 0, self.attachment_ids.ids)],
            "pan_in_person": self.in_person,
            "pan_may_replace": self.may_replace,
        }

    def _pan_send(self, request, sign_now=False, message=""):
        """Now, or at the moment that was picked. Returns where to go, if anywhere."""
        self.ensure_one()
        # Files of a window are gone when Odoo cleans up the window.
        request._pan_keep_files()
        if self.scheduled_on:
            request._pan_schedule(self.scheduled_on, message=message or "")
            return request.get_formview_action()
        request.action_send(sign_now=sign_now, message=message or "")
        return request._pan_after_send(sign_now)
