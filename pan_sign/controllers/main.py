from odoo import http
from odoo.addons.portal.controllers.portal import CustomerPortal
from odoo.addons.sign_oca.controllers.main import PortalSign
from odoo.exceptions import AccessError, MissingError
from odoo.http import request


class PanSignPortal(CustomerPortal):
    @http.route(
        "/pan_sign/signed/<int:signer_id>/<string:access_token>",
        type="http",
        auth="public",
        website=True,
    )
    def pan_sign_signed_document(self, signer_id, access_token, **kwargs):
        """The signed PDF with its audit trail, for a signer holding their link."""
        try:
            signer_sudo = self._document_check_access(
                "sign.oca.request.signer", signer_id, access_token
            )
        except (AccessError, MissingError):
            raise request.not_found()
        attachment = signer_sudo.request_id.pan_signed_attachment_id
        if not attachment:
            raise request.not_found()
        return request.make_response(
            attachment.raw,
            headers=[
                ("Content-Type", "application/pdf"),
                ("Content-Disposition", http.content_disposition(attachment.name)),
            ],
        )


class PanPortalSign(PortalSign):
    @http.route()
    def portal_download_signed(self, request_id, **kw):
        """The PDF is for a signer, their company's contacts as in the portal's
        list, or a user who can read the request."""
        user = request.env.user
        sign_request = request.env["sign.oca.request"].browse(request_id).exists()
        signer = sign_request.sudo().signer_ids.filtered_domain(
            [("partner_id", "child_of", user.partner_id.ids)]
        )
        active = sign_request.sudo().state in ("0_sent", "2_signed")
        if not (signer and active) and not sign_request.has_access("read"):
            raise request.not_found()
        return super().portal_download_signed(request_id, **kw)
