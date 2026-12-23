from odoo import api, models
from odoo.exceptions import UserError


class IrAttachment(models.Model):
    _inherit = "ir.attachment"

    def _pan_sign_check_locked(self):
        """The PDF of a request that went out stays the file that was sent or signed."""
        if self.env.su:
            return
        files = self.sudo().filtered(
            lambda a: a.res_model == "sign.oca.request" and a.res_field and a.res_id
        )
        if not files:
            return
        requests = self.env["sign.oca.request"].sudo().browse(files.mapped("res_id"))
        if any(r.state != "1_draft" for r in requests.exists()):
            raise UserError(
                self.env._("The document of a sent request can no longer change.")
            )

    @api.model_create_multi
    def create(self, vals_list):
        attachments = super().create(vals_list)
        attachments._pan_sign_check_locked()
        return attachments

    def write(self, vals):
        self._pan_sign_check_locked()
        result = super().write(vals)
        if "res_field" in vals or "res_id" in vals or "res_model" in vals:
            self._pan_sign_check_locked()
        return result

    def unlink(self):
        self._pan_sign_check_locked()
        return super().unlink()
