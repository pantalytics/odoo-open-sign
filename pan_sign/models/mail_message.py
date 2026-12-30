from odoo import api, models

from .signing_links import clean_file, without_links


class MailMessage(models.Model):
    _inherit = "mail.message"

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get("pan_sign_invitation"):
            for vals in vals_list:
                if vals.get("body"):
                    vals["body"] = without_links(self.env, vals["body"])
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("body"):
            vals = dict(vals, body=without_links(self.env, vals["body"]))
        return super().write(vals)


class MailThread(models.AbstractModel):
    _inherit = "mail.thread"

    def message_parse(self, message, save_original=False):
        """What comes in by mail, before a message or a new record is made of it."""
        parsed = super().message_parse(message, save_original=save_original)
        parsed["body"] = without_links(self.env, parsed.get("body"))
        parsed["attachments"] = [
            self._pan_without_links(file) for file in parsed.get("attachments") or []
        ]
        return parsed

    def _pan_without_links(self, file):
        name, content, *rest = file
        return self._Attachment(name, clean_file(self.env, name, content), *rest)
