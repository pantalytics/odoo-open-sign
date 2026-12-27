from odoo import api, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Domain

from .res_users import PICTURES


class IrAttachment(models.Model):
    _inherit = "ir.attachment"

    def _pan_sign_locked(self):
        """The files of a request that went out: the document it is about, the signed
        PDF, and what came along with a request made in the Sign app used before. And,
        from the start, those that are joined and what they are joined in."""
        parts = self._pan_sign_joined()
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

    def _pan_sign_joined(self):
        """Every document of several, and the PDF of all of them: each has a hash."""
        files = self.sudo().filtered(lambda a: a.res_id and a.res_field)
        joined = files.filtered(lambda a: a.res_model == "pan.sign.document")
        for model, parent in (
            ("sign.oca.request", "request_id"),
            ("sign.oca.template", "template_id"),
        ):
            whole = files.filtered(
                lambda a, m=model: a.res_model == m and a.res_field == "data"
            )
            if whole:
                documents = self.env["pan.sign.document"].sudo()
                found = documents.search([(parent, "in", whole.mapped("res_id"))])
                ids = set(found[parent].ids)
                joined |= whole.filtered(lambda a, ids=ids: a.res_id in ids)
        return joined

    def _pan_sign_private(self):
        """What somebody signs with. Odoo lets who sets it up pass by the field."""
        return self.sudo().filtered(
            lambda a: a.res_model == "res.users" and a.res_field in PICTURES
        )

    def _pan_sign_private_error(self):
        return AccessError(self.env._("A signature is for its owner only."))

    def _pan_sign_error(self):
        return UserError(
            self.env._("The document of a sent request can no longer change.")
        )

    def _check_access(self, operation):
        """Part of the access check, because Odoo's own routes ask that first and then
        go on as superuser."""
        result = super()._check_access(operation)
        if not self.env.su and (private := self._pan_sign_private().sudo(False)):
            forbidden = private | (result[0] if result else self.browse())
            return forbidden, self._pan_sign_private_error
        if operation in ("write", "unlink") and not self.env.su:
            locked = self._pan_sign_locked().sudo(False) & self
            if locked:
                forbidden = locked | (result[0] if result else self.browse())
                return forbidden, self._pan_sign_error
        return result

    @api.model
    def _search(self, domain, *args, bypass_access=False, **kwargs):
        """Leave them out, so that a list of files with these in it still opens."""
        domain = Domain(domain)
        if (
            not self.env.su
            and not bypass_access
            and any(
                c.field_expr in ("id", "res_field") for c in domain.iter_conditions()
            )
        ):
            domain &= Domain("res_model", "!=", "res.users") | Domain(
                "res_field", "not in", PICTURES
            )
        return super()._search(domain, *args, bypass_access=bypass_access, **kwargs)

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
        if not self.env.su and self._pan_sign_private():
            raise self._pan_sign_private_error()
        if not self.env.su and self._pan_sign_locked().filtered("res_field"):
            raise self._pan_sign_error()

    def _delete_and_notify(self, message=None):
        if self._pan_sign_locked():
            raise self._pan_sign_error()
        return super()._delete_and_notify(message)
