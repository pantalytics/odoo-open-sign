import base64

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from cryptography.x509.oid import ExtensionOID

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import format_date


class ResCompany(models.Model):
    _inherit = "res.company"

    pan_seal = fields.Boolean(
        string="Digital seal",
        groups="base.group_system",
        prefetch=False,
        help="Signed documents get a signature of the certificate of this company, so "
        "every PDF reader shows it when somebody changes the file.",
    )
    pan_seal_certificate_id = fields.Many2one(
        "certificate.certificate",
        string="Certificate",
        groups="base.group_system",
        prefetch=False,
        ondelete="restrict",
    )
    pan_seal_visible = fields.Boolean(
        string="Line on the first page",
        groups="base.group_system",
        prefetch=False,
    )

    @api.constrains("pan_seal_certificate_id")
    def _check_pan_seal_certificate_id(self):
        for company in self.sudo():
            certificate = company.pan_seal_certificate_id
            if certificate and certificate.company_id not in company.parent_ids:
                raise ValidationError(
                    self.env._("This certificate is of another company.")
                )

    def _pan_seal_problem(self):
        """Why documents of this company cannot be sealed now, or False."""
        self.ensure_one()
        _ = self.env._
        certificate = self.sudo().pan_seal_certificate_id.with_context(bin_size=False)
        if not certificate:
            return _("No certificate is chosen.")
        if not certificate.active:
            return _("The certificate is archived.")
        if certificate.loading_error or not certificate.pem_certificate:
            return _("The certificate cannot be read.")
        now = fields.Datetime.now()
        if certificate.date_end < now:
            return _(
                "The certificate expired on %s.",
                format_date(self.env, certificate.date_end),
            )
        if certificate.date_start > now:
            return _(
                "The certificate is valid from %s.",
                format_date(self.env, certificate.date_start),
            )
        key = certificate.private_key_id
        if not key or not key.pem_key or key.loading_error:
            return _("The private key of the certificate is not here.")
        loaded = self._pan_seal_x509(certificate)
        if not isinstance(
            loaded.public_key(), rsa.RSAPublicKey | ec.EllipticCurvePublicKey
        ):
            return _("Only a certificate with an RSA or EC key can seal a document.")
        try:
            fits = key._get_public_key_bytes(formatting="raw") == (
                loaded.public_key().public_bytes(
                    Encoding.DER, PublicFormat.SubjectPublicKeyInfo
                )
            )
        except ValueError:
            fits = False
        if key.public or not fits:
            return _("The private key is not the one of this certificate.")
        try:
            usage = loaded.extensions.get_extension_for_oid(
                ExtensionOID.KEY_USAGE
            ).value
        except x509.ExtensionNotFound:
            return False
        if not (usage.digital_signature or usage.content_commitment):
            return _("The certificate is not made for signing.")
        return False

    def _pan_seal_x509(self, certificate):
        return x509.load_pem_x509_certificate(
            base64.b64decode(certificate.with_context(bin_size=False).pem_certificate)
        )

    def _pan_seal_verify(self, signature, data):
        """Raises when a PDF reader would not accept this signature either."""
        public = self._pan_seal_x509(self.sudo().pan_seal_certificate_id).public_key()
        if isinstance(public, rsa.RSAPublicKey):
            public.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())
        else:
            public.verify(signature, data, ec.ECDSA(hashes.SHA256()))

    def _pan_seal_parts(self):
        """What the seal needs: the certificate, those above it and the kind of key."""
        self.ensure_one()
        own = above = self.sudo().pan_seal_certificate_id
        chain = []
        while (above := above.issuer_cert_id) and above not in chain:
            chain.append(above)
        leaf = self._pan_seal_x509(own)
        is_rsa = isinstance(leaf.public_key(), rsa.RSAPublicKey)
        return (
            leaf.public_bytes(Encoding.DER),
            [self._pan_seal_x509(c).public_bytes(Encoding.DER) for c in chain],
            "rsa" if is_rsa else "ec",
        )


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_seal = fields.Boolean(related="company_id.pan_seal", readonly=False)
    pan_seal_certificate_id = fields.Many2one(
        related="company_id.pan_seal_certificate_id",
        readonly=False,
        domain="[('company_id', 'parent_of', company_id), ('private_key_id', '!=', False)]",
    )
    pan_seal_visible = fields.Boolean(
        related="company_id.pan_seal_visible", readonly=False
    )
    pan_seal_date_end = fields.Datetime(
        related="pan_seal_certificate_id.date_end", string="Valid until"
    )
    pan_seal_serial = fields.Char(
        related="pan_seal_certificate_id.serial_number", string="Serial number"
    )
    pan_seal_problem = fields.Char(compute="_compute_pan_seal_problem")

    @api.depends("company_id", "pan_seal", "pan_seal_certificate_id")
    def _compute_pan_seal_problem(self):
        for settings in self:
            company = settings.company_id
            saved = company.sudo().pan_seal_certificate_id
            same = saved == settings.pan_seal_certificate_id
            settings.pan_seal_problem = (
                settings.pan_seal and same and company._pan_seal_problem()
            )
