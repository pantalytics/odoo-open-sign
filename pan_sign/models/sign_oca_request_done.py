import base64

from odoo import fields, models
from odoo.tools.pdf import merge_pdf

from . import pdf_pages


class SignOcaRequest(models.Model):
    """What happens once everyone has signed."""

    _inherit = "sign.oca.request"

    def _pan_audit_trail_pdf(self):
        self = self._pan_for_everyone()
        _ = self.env._
        logs = (
            self.env["sign.oca.request.log"]
            .sudo()
            .search([("request_id", "=", self.id)], order="date, id")
        )
        actions = dict(logs._fields["action"]._description_selection(self.env))
        record = self._pan_source_record()

        def utc(value):
            return f"{fields.Datetime.to_string(value)} UTC" if value else ""

        facts = [
            (_("Document"), self.name),
            (_("Request"), f"#{self.id}"),
            (_("Related record"), record.display_name if record else ""),
            (_("Sent by"), f"{self.user_id.name} <{self.user_id.email or ''}>"),
            (_("Company"), self.company_id.name),
            (_("Created"), utc(self.create_date)),
            (_("Completed"), utc(self.pan_completed_on)),
            (_("Original document SHA-256"), self.pan_original_hash or ""),
            (_("Signed document SHA-256"), self.pan_signed_hash or ""),
            (
                _("Signature type"),
                _(
                    "Simple electronic signature (eIDAS, Regulation (EU) No 910/2014, art. 3(10))"
                ),
            ),
            (
                _("How signers were identified"),
                _(
                    "A personal link sent to the signer's email address. Whoever opens it can sign."
                ),
            ),
        ]
        signer_rows = []
        for signer in self.signer_ids:
            sign_log = logs.filtered(
                lambda log, s=signer: log.signer_id == s and log.action == "sign"
            )[-1:]
            signer_rows.append(
                (
                    signer.partner_id.name,
                    signer.pan_email or signer.partner_id.email or "",
                    utc(signer.signed_on),
                    sign_log.ip or "",
                    sign_log.pan_user_agent or "",
                )
            )
        event_rows = [
            (
                utc(log.date),
                ": ".join(
                    str(p)
                    for p in (actions.get(log.action, log.action), log.pan_note)
                    if p
                ),
                log._pan_who(),
                log.ip or "",
            )
            for log in logs
        ]
        labels = {
            "signer_header": [
                _("Signer"),
                _("Email"),
                _("Signed on"),
                _("IP"),
                _("Browser"),
            ],
            "event_header": [_("When"), _("What"), _("Who"), _("IP")],
            "footer": _(
                "The hashes are of the files kept in Odoo: the document as sent, and the signed document before this page was added."
            ),
        }
        return pdf_pages.audit_trail_page(
            _("Audit trail"), facts, signer_rows, event_rows, labels
        )

    def _pan_finalize(self):
        self.ensure_one()
        if self.state != "2_signed" or self.pan_completed_on:
            return
        _ = self._pan_for_sender().env._
        signed_pdf = self._pan_document()
        self.sudo().write(
            {
                "pan_signed_hash": pdf_pages.sha256(signed_pdf),
                "pan_completed_on": fields.Datetime.now(),
            }
        )
        self._set_action_log("pan_completed")
        final_pdf = merge_pdf([signed_pdf, self._pan_audit_trail_pdf()])
        self.sudo().write(
            {
                "pan_signed_pdf": base64.b64encode(final_pdf),
                "pan_file_hash": pdf_pages.sha256(final_pdf),
            }
        )
        thread = self._pan_thread()
        attachment = (
            self.env["ir.attachment"]
            .sudo()
            .create(
                {
                    "name": self._pan_signed_name(),
                    "raw": final_pdf,
                    "mimetype": "application/pdf",
                    "res_model": thread._name,
                    "res_id": thread.id,
                }
            )
        )
        self.sudo().pan_signed_attachment_id = attachment
        self._pan_tell_sender(
            _("Signed by everyone: %s", self.name),
            _("%(document)s is signed by everyone.", document=self.name),
            attachment_ids=attachment.ids,
        )
        self._pan_notify(
            self.signer_ids.filtered(lambda s: s.partner_id != self.user_id.partner_id),
            "pan_sign.mail_template_sign_completed",
            attachment.ids,
        )

    def _pan_signed_name(self):
        name = self.name[:-4] if self.name.lower().endswith(".pdf") else self.name
        words = self._pan_for_everyone().env
        return words._("%(document)s (signed).pdf", document=name)

    def _pan_download(self):
        """The file to hand out: with its audit trail once everyone has signed."""
        self.ensure_one()
        request = self.sudo()
        if request.state == "2_signed":
            kept = request.with_context(bin_size=False).pan_signed_pdf
            # Signed before the request kept its own copy: the one on the record.
            pdf = base64.b64decode(kept or b"") or request.pan_signed_attachment_id.raw
            return self._pan_signed_name(), pdf or request._pan_document()
        name = self.name if self.name.lower().endswith(".pdf") else f"{self.name}.pdf"
        return name, request._pan_document()
