from odoo import api, models
from odoo.exceptions import UserError


class IrAttachment(models.Model):
    _inherit = "ir.attachment"

    def _pan_sign_locked(self):
        """The files of a request that went out: the document it is about, the signed
        PDF, and what came along with a request made in the Sign app used before."""
        parts = self.sudo().filtered(
            lambda a: a.res_model == "pan.sign.document" and a.res_id and a.res_field
        )
        if parts:
            documents = self.env["pan.sign.document"].sudo()
            documents = documents.browse(parts.mapped("res_id")).exists()
            sent = documents.filtered(
                lambda d: (
                    d.request_id.state in ("0_sent", "2_signed", "3_cancel")
                    or d.request_id.pan_scheduled_on
                )
            )
            parts = parts.filtered(lambda a: a.res_id in sent.ids)
        files = self.sudo().filtered(
            lambda a: a.res_model == "sign.oca.request" and a.res_id
        )
        if not files:
            return parts
        requests = self.env["sign.oca.request"].sudo().browse(files.mapped("res_id"))
        closed = requests.exists().filtered(
            lambda r: r.state != "1_draft" or r.pan_scheduled_on
        )
        locked = files.filtered(
            lambda a: (
                a.res_id in closed.ids
                and (a.res_field or closed.browse(a.res_id).pan_imported)
            )
        )
        return (
            parts
            | locked
            | (files & (closed.pan_signed_attachment_id | closed.pan_attachment_ids))
        )

    def _pan_sign_error(self):
        return UserError(
            self.env._("The document of a sent request can no longer change.")
        )

    def _check_access(self, operation):
        """Part of the access check, because Odoo's own routes ask that first and then
        go on as superuser."""
        result = super()._check_access(operation)
        if operation in ("write", "unlink") and not self.env.su:
            locked = self._pan_sign_locked().sudo(False) & self
            if locked:
                forbidden = locked | (result[0] if result else self.browse())
                return forbidden, self._pan_sign_error
        return result

    @api.model_create_multi
    def create(self, vals_list):
        attachments = super().create(vals_list)
        attachments._pan_sign_check_placed()
        return attachments

    def write(self, vals):
        result = super().write(vals)
        if {"res_model", "res_id", "res_field"} & vals.keys():
            self._pan_sign_check_placed()
        return result

    def _pan_sign_check_placed(self):
        """No other file takes the place of the document either."""
        if not self.env.su and self._pan_sign_locked().filtered("res_field"):
            raise self._pan_sign_error()

    def _delete_and_notify(self, message=None):
        if self._pan_sign_locked():
            raise self._pan_sign_error()
        return super()._delete_and_notify(message)
