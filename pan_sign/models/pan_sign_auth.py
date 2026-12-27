from odoo import fields, models
from odoo.exceptions import UserError


class PanSignAuth(models.AbstractModel):
    """An extra step before a signature counts, next to the link in the mail.

    A method is a value of ``pan_extra_auth`` (selection_add on the models below and on
    the two send windows) and a model ``pan.sign.auth.<value>`` that inherits this one.
    Give the selection an ``ondelete`` that keeps the value: a signer whose method is not
    here any more has to wait, not to sign without it."""

    _name = "pan.sign.auth"
    _description = "Extra step before signing"

    def _pan_problem(self, signer):
        """Why this signer cannot do the step, in words for the sender, or False."""
        return False

    def _pan_prepare(self, signer):
        """The request is sent: keep what the step needs, so it cannot change later."""

    def _pan_step(self, signer, answer):
        """One try, inside the call that signs. True when it is done, or else a dict
        with what the page needs to ask again. ``answer`` is a dict from the browser.

        A wrong answer is returned and never raised: raising would undo the count of
        tries. Who is done writes ``pan_identified_by``."""
        raise NotImplementedError


class SignOcaRole(models.Model):
    _inherit = "sign.oca.role"

    pan_extra_auth = fields.Selection(
        [],
        string="Extra step",
        help="What a signer with this role shows next to the link in the mail. Who "
        "sends can ask it of others too, but not leave it out here.",
    )


class SignOcaRequestSigner(models.Model):
    _inherit = "sign.oca.request.signer"

    pan_extra_auth = fields.Selection(
        [],
        string="Extra step",
        help="What this signer shows next to the link in the mail.",
    )

    def _pan_auth(self):
        """The method of this signer. Without it nobody signs: never skip the step."""
        self.ensure_one()
        method = self.pan_extra_auth or self.sudo().role_id.pan_extra_auth
        name = f"pan.sign.auth.{method}"
        if name not in self.env:
            raise UserError(
                self.env._(
                    "%(signer)s cannot sign: the app for the extra step is not installed.",
                    signer=self.partner_id.display_name,
                )
            )
        return self.env[name]
