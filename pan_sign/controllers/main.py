from odoo import http
from odoo.addons.portal.controllers.portal import CustomerPortal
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
