import base64

from odoo import fields, models
from odoo.tools.pdf import merge_pdf

from . import pdf_pages
from .sign_oca_request_log import SENT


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
        ]
        for number, document in enumerate(self._pan_envelope(), 1):
            facts.append(
                (
                    _("Document %s", number),
                    _(
                        "%(name)s, pages %(pages)s, SHA-256 %(hash)s",
                        name=document.name,
                        pages=document.pages,
                        hash=document.file_hash,
                    ),
                )
            )
        if copies := self.pan_cc_ids:
            facts.append((_("Copy to"), ", ".join(copies.mapped("display_name"))))
        facts += self._pan_identified_facts(logs)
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

    def _pan_identified_facts(self, logs):
        """One line when it was the same for everyone, or one per signer."""
        _ = self.env._
        label = _("How signers were identified")
        how = {s: s._pan_identified(logs) for s in self.signer_ids}
        if len(set(how.values())) == 1:
            return [(label, next(iter(how.values())))]
        return [(label, f"{s.partner_id.name}: {text}") for s, text in how.items()]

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
        self._pan_send_copies(attachment)

    def _pan_signed_name(self, name=None):
        name = name or self.name
        name = name[:-4] if name.lower().endswith(".pdf") else name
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


class SignOcaRequestSigner(models.Model):
    _inherit = "sign.oca.request.signer"

    def _pan_identified(self, logs):
        """How we know who signed, as it went and not as it was meant to go."""
        self.ensure_one()
        _ = self.env._
        if self.pan_in_person_by:
            return _(
                "In person, on the device of %(user)s, who handed it over. Not with a link sent by mail.",
                user=self.pan_in_person_by.name,
            )
        mine = logs.filtered(lambda log: log.signer_id == self)
        signed = mine.filtered(lambda log: log.action == "sign")[-1:]
        mailed = mine.filtered(lambda log: log.action in SENT)
        if signed and not mailed and signed.uid.partner_id == self.partner_id:
            return _("Logged in to Odoo as %(login)s.", login=signed.uid.login)
        return _(
            "A personal link sent to the signer's email address. Whoever opens it can sign."
        )
