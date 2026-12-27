import base64
import re

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.pdf import merge_pdf

from ..models import languages, pdf_pages


class PanSignSend(models.TransientModel):
    _name = "pan.sign.send"
    _description = "Send for signature"

    res_model = fields.Char(readonly=True)
    res_id = fields.Integer(readonly=True)
    name = fields.Char(string="Document name", required=True)
    source = fields.Selection(
        [
            ("report", "Print the record"),
            ("attachment", "A PDF on the record"),
            ("upload", "Upload a PDF"),
        ],
        string="Document",
        required=True,
        default="report",
    )
    report_id = fields.Many2one(
        "ir.actions.report",
        string="Report",
        domain="[('model', '=', res_model), ('report_type', '=', 'qweb-pdf')]",
    )
    attachment_id = fields.Many2one(
        "ir.attachment",
        string="PDF",
        domain="[('res_model', '=', res_model), ('res_id', '=', res_id), ('mimetype', '=', 'application/pdf')]",
    )
    upload = fields.Binary(string="File")
    upload_name = fields.Char()
    signer_ids = fields.One2many("pan.sign.send.signer", "wizard_id", string="Signers")
    placement = fields.Selection(
        [
            ("page", "On a signature page added at the end"),
            ("last_page", "At the bottom of the last page"),
            ("manual", "I place the fields myself, then send"),
        ],
        string="Where to sign",
        required=True,
        default="page",
    )
    message = fields.Html(sanitize=True)
    valid_until = fields.Date(
        string="Valid until", help="Nobody can sign after this day."
    )
    reminder_days = fields.Integer(string="Remind every (days)", default=3)
    in_order = fields.Boolean(
        string="Signing order",
        help="Each signer is asked once the one before has signed. Off: everyone at once.",
    )
    has_open = fields.Boolean(compute="_compute_has_open")
    cancel_open = fields.Boolean(
        string="Cancel the earlier request",
        help="It is still waiting for signatures. Its link stops working.",
    )

    @api.depends("res_model", "res_id")
    def _compute_has_open(self):
        for wizard in self:
            wizard.has_open = bool(wizard._open_requests())

    def _open_requests(self):
        Request = self.env["sign.oca.request"]
        if not self.res_model or not self.res_id:
            return Request
        return Request._pan_open_prints(self.env[self.res_model].browse(self.res_id))

    @api.model
    def default_get(self, fields_list):
        values = super().default_get(fields_list)
        model = self.env.context.get("active_model")
        res_id = self.env.context.get("active_id")
        if not model or not res_id or self.env.context.get("pan_sign_no_record"):
            return dict(values, source="upload")
        record = self.env[model].browse(res_id)
        values.update(res_model=model, res_id=res_id, name=record.display_name)
        if hasattr(record, "_pan_sign_default_report"):
            values["report_id"] = record._pan_sign_default_report().id
            values["cancel_open"] = record._pan_sign_replaces_open()
            partners = record._pan_sign_default_signers()
            values["signer_ids"] = [
                fields.Command.create({"partner_id": p.id, "sequence": i})
                for i, p in enumerate(partners)
            ]
        if not values.get("report_id"):
            values["source"] = "attachment"
        return values

    def _record(self):
        if not self.res_model:
            return None
        record = self.env[self.res_model].browse(self.res_id).exists()
        if not record:
            raise UserError(self.env._("The record is gone."))
        record.check_access("read")
        return record

    def _company(self, record):
        """The company of the record is the one that asks for the signature."""
        company = record is not None and "company_id" in record._fields
        return (company and record.company_id) or self.env.company

    @api.onchange("upload_name")
    def _onchange_upload_name(self):
        if self.upload_name and not self.name:
            self.name = re.sub(r"\.pdf$", "", self.upload_name, flags=re.IGNORECASE)

    def _pan_render_report(self):
        content, kind = self.env["ir.actions.report"]._render_qweb_pdf(
            self.report_id, [self.res_id]
        )
        if kind != "pdf":
            raise UserError(
                self.env._("This Odoo cannot print PDFs. Upload the PDF instead.")
            )
        return content

    def _document_pdf(self):
        self.ensure_one()
        if self.source == "report":
            if not self.report_id:
                raise UserError(self.env._("Pick the report to send."))
            return self._pan_render_report()
        if self.source == "attachment":
            if not self.attachment_id:
                raise UserError(self.env._("Pick the PDF to send."))
            return self.attachment_id.raw
        if not self.upload:
            raise UserError(self.env._("Upload the PDF to send."))
        return base64.b64decode(self.upload)

    def _roles(self, count):
        """A role per signer. One that was deleted is made again when it is needed."""
        Role = self.env["sign.oca.role"].sudo()
        roles = Role
        for number in range(1, count + 1):
            name = self.env._("Signer %s", number)
            role = self.env.ref(
                f"pan_sign.sign_role_signer_{number}", raise_if_not_found=False
            )
            role = role or Role.search(
                [
                    ("name", "in", (name, f"Signer {number}")),
                    ("id", "not in", roles.ids),
                ],
                limit=1,
            )
            roles += role.sudo() if role else Role.create({"name": name})
        return roles

    def _in_language_of_signers(self):
        """For the words in the document, which every signer reads."""
        return self.with_context(
            lang=languages.shared(
                self.env, self.signer_ids.partner_id, self._company(self._record())
            )
        )

    def _field_names(self):
        _ = self.env._
        return {"signature": _("Signature"), "name": _("Name"), "date": _("Date")}

    def _field_name(self, kind, field):
        """In the language of the signers, unless somebody gave the field a name."""
        ours = {
            self.with_context(lang=code)._field_names()[kind]
            for code, _name in self.env["res.lang"].get_installed()
        } | {kind.capitalize()}
        if field and field.name not in ours:
            return field.name
        return self._in_language_of_signers()._field_names()[kind]

    def _signatory_data(self, pdf, roles):
        # The record of a field may be deleted; what is placed is then the same.
        kinds = {
            "signature": ("sign_oca.sign_field_signature", "signature"),
            "name": ("sign_oca.sign_field_name", "text"),
            "date": ("pan_sign.sign_field_date", "text"),
        }
        defaults = {"name": "name", "date": pdf_pages.DATE}
        if self.placement == "manual":
            return {}
        pages = pdf_pages.checked_page_count(self.env, pdf)
        data = {}
        item_id = 1
        for index, role in enumerate(roles):
            if self.placement == "page":
                layout = pdf_pages.page_layout(index)
            else:
                layout = pdf_pages.last_page_layout(index)
            for kind in ("signature", "name", "date"):
                xmlid, field_type = kinds[kind]
                field = self.env.ref(xmlid, raise_if_not_found=False)
                name = self._field_name(kind, field)
                data[str(item_id)] = dict(
                    layout[kind],
                    id=item_id,
                    field_id=field.id if field else False,
                    field_type=field.field_type if field else field_type,
                    name=name,
                    role_id=role.id,
                    page=pages,
                    required=True,
                    value=False,
                    default_value=(
                        field.default_value if field else defaults.get(kind, False)
                    ),
                    placeholder=name,
                    tabindex=item_id,
                    **(field._pan_item_vals() if field else {}),
                )
                item_id += 1
        return data

    def action_send(self):
        self.ensure_one()
        signers = self.signer_ids.sorted("sequence")
        if not signers:
            raise UserError(self.env._("Add at least one signer."))
        if len(signers) > pdf_pages.MAX_SIGNERS:
            raise UserError(
                self.env._(
                    "At most %(max)s signers per document.", max=pdf_pages.MAX_SIGNERS
                )
            )
        missing = signers.filtered(lambda s: not s.partner_id.email)
        if missing:
            raise UserError(
                self.env._(
                    "These signers have no email address: %(names)s",
                    names=", ".join(missing.mapped("partner_id.display_name")),
                )
            )
        record = self._record()
        pdf = self._document_pdf()
        pdf_pages.checked_page_count(self.env, pdf)
        if self.placement == "page":
            words = self._in_language_of_signers()
            labels = {
                "heading": words.env._("Signatures"),
                "intro": words.env._(
                    "By signing, each signer agrees to the document above."
                ),
                **words._field_names(),
            }
            # A name the font cannot print is on the page as the address it is sent to.
            names = [
                s.email
                if pdf_pages.unprintable(s.partner_id.name)
                else s.partner_id.name
                for s in signers
            ]
            page = pdf_pages.signature_page(self.name, names, labels)
            pdf = merge_pdf([pdf, page])
        roles = self._roles(len(signers))
        digest = False
        if self.source == "report" and hasattr(record, "_pan_sign_digest"):
            digest = record._pan_sign_digest()
        request = self.env["sign.oca.request"].create(
            {
                "name": self.name,
                "filename": f"{self.name}.pdf",
                "data": base64.b64encode(pdf),
                "record_ref": f"{record._name},{record.id}" if record else False,
                "company_id": self._company(record).id,
                "pan_message": self.message,
                "pan_valid_until": self.valid_until,
                "pan_managed": True,
                "pan_reminder_days": self.reminder_days,
                "signatory_data": self._signatory_data(pdf, roles),
                "signer_ids": [
                    fields.Command.create(
                        {
                            "partner_id": s.partner_id.id,
                            "role_id": role.id,
                            "pan_sequence": number,
                            "pan_extra_auth": s.pan_extra_auth,
                        }
                    )
                    for number, (s, role) in enumerate(
                        zip(signers, roles, strict=True), 1
                    )
                ],
                "pan_in_order": self.in_order,
            }
        )
        printed = self.source == "report"
        request.sudo().write(
            {
                "pan_record_digest": digest,
                "pan_printed": "yes" if printed else "no",
                "pan_replaces_open": printed and self.cancel_open,
            }
        )
        if self.placement == "manual":
            return request.get_formview_action()
        request.action_send(message=self.message or "")
        asked = request.sudo()._pan_unsigned()
        if not request.pan_posts_on_record:
            # Nothing shows on the record itself: open what was sent.
            return request.get_formview_action()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": self.env._(
                    "Sent for signature to %(names)s.",
                    names=", ".join(asked.mapped("partner_id.display_name")),
                ),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }


class PanSignSendSigner(models.TransientModel):
    _name = "pan.sign.send.signer"
    _description = "Signer to invite"
    _order = "sequence, id"

    wizard_id = fields.Many2one("pan.sign.send", required=True, ondelete="cascade")
    sequence = fields.Integer(default=10)
    partner_id = fields.Many2one("res.partner", string="Signer", required=True)
    email = fields.Char(related="partner_id.email")
    pan_extra_auth = fields.Selection(
        [],
        string="Extra step",
        help="What this signer shows next to the link in the mail.",
    )
