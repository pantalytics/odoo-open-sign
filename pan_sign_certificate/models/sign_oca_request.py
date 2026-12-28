import logging

import psycopg2

from odoo import fields, models
from odoo.addons.pan_sign.models import pdf_pages
from odoo.addons.pan_sign.models.sign_oca_request_log import keep

from . import pdf_seal

_logger = logging.getLogger(__name__)

# In the context while a file is made that gets a seal. Not something a caller from
# outside can send along: an audit trail never says "sealed" because somebody asked.
SEALING = object()


class SignOcaRequestLog(models.Model):
    _inherit = "sign.oca.request.log"

    # Both come after the audit trail is made: the seal is over it.
    action = fields.Selection(
        selection_add=[("pan_sealed", "Sealed"), ("pan_unsealed", "Not sealed")],
        ondelete={"pan_sealed": keep, "pan_unsealed": keep},
    )


class SignOcaRequest(models.Model):
    _inherit = "sign.oca.request"

    pan_sealed_with = fields.Char(
        string="Sealed with",
        copy=False,
        readonly=True,
        help="The certificate of the company that sealed the signed document.",
    )

    def _pan_status_fields(self):
        return super()._pan_status_fields() | {"pan_sealed_with"}

    def _pan_seal_name(self):
        certificate = self.company_id.sudo().pan_seal_certificate_id
        return f"{certificate.subject_common_name} ({certificate.serial_number})"

    def _pan_audit_facts(self):
        facts = super()._pan_audit_facts()
        if self.env.context.get("pan_sealing") is not SEALING:
            return facts
        _ = self.env._
        certificate = self.company_id.sudo().pan_seal_certificate_id
        return [
            *facts,
            (
                _("Digital seal"),
                _(
                    "This file is sealed by %(company)s with the certificate %(certificate)s, valid until %(until)s UTC. A PDF reader shows whether it was changed since. The seal is of the company: it is not an advanced or qualified signature of a signer.",
                    company=self.company_id.name,
                    certificate=self._pan_seal_name(),
                    until=fields.Datetime.to_string(certificate.date_end),
                ),
            ),
        ]

    def _pan_finished_pdf(self, signed_pdf):
        company = self.company_id
        if not company.sudo().pan_seal:
            return super()._pan_finished_pdf(signed_pdf)
        problem = self._pan_for_sender().company_id._pan_seal_problem()
        if not problem:
            try:
                # On its own: a seal that fails leaves nothing half done.
                with self.env.cr.savepoint():
                    request = self.with_context(pan_sealing=SEALING)
                    pdf = super(SignOcaRequest, request)._pan_finished_pdf(signed_pdf)
                    sealed = request._pan_sealed(pdf)
                    name = self._pan_seal_name()
                    self.sudo().pan_sealed_with = name
                    self._set_action_log("pan_sealed", pan_note=name)
                return sealed
            except psycopg2.Error:
                raise
            except Exception:
                _logger.exception("Sign request %s could not be sealed", self.id)
                problem = self._pan_for_sender().env._("The seal could not be made.")
        pdf = super()._pan_finished_pdf(signed_pdf)
        self._pan_not_sealed(problem)
        return pdf

    def _pan_cut(self, document):
        """A seal is over the whole file, so a part has none: cut from the document as
        it was before the seal, it says that it is a copy and of what."""
        if self.state != "2_signed" or not self.pan_sealed_with:
            return super()._pan_cut(document)
        pdf = pdf_pages.cut(
            self._pan_document(), document.first_page, document.last_page
        )
        line = self._pan_for_everyone().env._(
            "Copy of pages %(pages)s, without the digital seal. The sealed document is %(document)s.",
            pages=document.pages,
            document=self._pan_signed_name(),
        )
        return pdf_pages.bottom_line(pdf, line)[0]

    def _pan_not_sealed(self, problem):
        """Signed is signed: the document is done without the seal, and says nothing
        about one. The sender hears it, because they expected it."""
        self._set_action_log("pan_unsealed", pan_note=problem)
        _ = self._pan_for_sender().env._
        self._pan_tell_sender(
            _("Not sealed: %s", self.name),
            _(
                "%(document)s is signed by everyone, but has no digital seal. Ask your administrator to look at the certificate in the settings of Sign.",
                document=self.name,
            ),
            problem,
        )

    def _pan_sealed(self, pdf):
        company = self.company_id.sudo()
        when = self.pan_completed_on or fields.Datetime.now()
        rect = None
        if company.pan_seal_visible:
            line = self._pan_for_everyone().env._(
                "Digitally sealed by %(company)s on %(when)s UTC, certificate %(serial)s",
                company=company.name,
                when=fields.Datetime.to_string(when),
                serial=company.pan_seal_certificate_id.serial_number,
            )
            pdf, rect = pdf_pages.bottom_line(pdf, line)
        certificate, chain, kind = company._pan_seal_parts()
        key = company.pan_seal_certificate_id.private_key_id

        def sign(data):
            signature = key._sign(data, hashing_algorithm="sha256", formatting="raw")
            company._pan_seal_verify(signature, data)
            return signature

        return pdf_seal.seal(
            pdf, certificate, chain, kind, sign, when, company.name, rect=rect
        )
