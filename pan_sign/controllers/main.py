import logging

from odoo import SUPERUSER_ID, http
from odoo.addons.pan_sign.models import languages
from odoo.addons.portal.controllers.portal import CustomerPortal
from odoo.addons.sign_oca.controllers.main import PortalSign
from odoo.exceptions import AccessError, MissingError, UserError
from odoo.http import request
from odoo.tools import consteq

_logger = logging.getLogger(__name__)


def _pdf_response(name, content, download=True):
    disposition = "attachment" if download else "inline"
    return request.make_response(
        content,
        headers=[
            ("Content-Type", "application/pdf"),
            ("Content-Disposition", http.content_disposition(name, disposition)),
            ("X-Content-Type-Options", "nosniff"),
        ],
    )


class PanSignPortal(CustomerPortal):
    def _document_check_access(self, model_name, document_id, access_token=None):
        """A signing link opens with its own token only, whoever is logged in."""
        if model_name != "sign.oca.request.signer":
            return super()._document_check_access(model_name, document_id, access_token)
        signer = (
            request.env[model_name]
            .with_user(SUPERUSER_ID)
            .browse(int(document_id))
            .exists()
        )
        if not signer or signer.pan_replaced_on:
            raise MissingError(request.env._("This document does not exist."))
        token = signer.access_token
        if not token or not access_token or not consteq(token, access_token):
            # Or the device that whoever sent it handed over, while they are logged in.
            user = signer.env["res.users"].browse(request.session.uid or [])
            signer = signer._pan_with_person(access_token, user)
        if not signer:
            raise AccessError(request.env._("This link is not valid."))
        return self._pan_in_language_of(signer)

    def _pan_in_language_of(self, signer):
        """The page follows the mail with its link, whatever this browser was set to."""
        lang = languages.reads(
            signer.env, signer.partner_id, signer.request_id.company_id
        )
        request.update_context(lang=lang)
        request.lang = request.env["res.lang"]._get_data(code=lang)
        return signer.with_context(lang=lang)

    def _pan_signer(self, signer_id, access_token):
        try:
            return self._document_check_access(
                "sign.oca.request.signer", signer_id, access_token
            )
        except (AccessError, MissingError):
            raise request.not_found()

    @http.route(
        "/pan_sign/signed/<int:signer_id>/<string:access_token>",
        type="http",
        auth="public",
        website=True,
    )
    def pan_sign_signed_document(self, signer_id, access_token, **kwargs):
        """The signed PDF with its audit trail, for a signer holding their link."""
        sign_request = self._pan_signer(signer_id, access_token).request_id
        if sign_request.state != "2_signed":
            raise request.not_found()
        return _pdf_response(*sign_request._pan_download())

    @http.route(
        "/pan_sign/open/<int:signer_id>", type="http", auth="user", website=True
    )
    def pan_sign_open(self, signer_id, **kwargs):
        """From the inbox of a user to their own signing link."""
        signer = request.env["sign.oca.request.signer"].sudo().browse(signer_id)
        if (
            not signer.exists()
            or signer.pan_replaced_on
            or signer.partner_id != request.env.user.partner_id
        ):
            raise request.not_found()
        signer._portal_ensure_token()
        return request.redirect(signer.access_url)

    @http.route(
        "/pan_sign/refuse/<int:signer_id>/<string:access_token>",
        type="http",
        auth="public",
        website=True,
        methods=["GET", "POST"],
    )
    def pan_sign_refuse(self, signer_id, access_token, reason="", **kwargs):
        signer = self._pan_signer(signer_id, access_token)
        if signer._pan_is_open():
            if request.httprequest.method != "POST":
                return request.render("pan_sign.portal_refuse", {"signer": signer})
            signer._pan_refuse(reason, access_token=access_token)
        return request.redirect(signer._pan_url())

    @http.route(
        "/pan_sign/signed/<int:signer_id>/<string:access_token>/<int:document_id>",
        type="http",
        auth="public",
        website=True,
    )
    def pan_sign_signed_part(self, signer_id, access_token, document_id, **kwargs):
        """One of the documents that were signed together."""
        sign_request = self._pan_signer(signer_id, access_token).request_id
        document = sign_request._pan_envelope().filtered(lambda d: d.id == document_id)
        if sign_request.state != "2_signed" or not document:
            raise request.not_found()
        return _pdf_response(*sign_request._pan_download_document(document))

    @http.route("/pan_sign/document/<int:document_id>", type="http", auth="user")
    def pan_sign_document(self, document_id, **kwargs):
        """The same for a user who can read the request, or its template."""
        document = request.env["pan.sign.document"].browse(document_id).exists()
        if not document or not document.has_access("read"):
            raise request.not_found()
        sign_request = document.request_id
        if not sign_request:
            return _pdf_response(f"{document.name}.pdf", document._pan_content())
        if not sign_request.has_access("read"):
            raise request.not_found()
        own = sign_request.sudo().signer_ids.filtered(
            lambda s: s.partner_id == request.env.user.partner_id
        )
        # Somebody who only signs it has to wait for their turn, as with the whole.
        colleague = request.env.user.has_group("sign_oca.sign_oca_group_user")
        if not colleague and not any(signer._pan_may_read() for signer in own):
            raise request.not_found()
        return _pdf_response(*sign_request.sudo()._pan_download_document(document))

    # -- in person -----------------------------------------------------------

    def _pan_in_person_request(self, request_id):
        sign_request = request.env["sign.oca.request"].sudo().browse(request_id)
        if (
            not sign_request.exists()
            or sign_request.user_id != request.env.user
            or not sign_request.pan_in_person
        ):
            raise request.not_found()
        return sign_request

    @http.route(
        "/pan_sign/in_person/<int:request_id>", type="http", auth="user", website=True
    )
    def pan_sign_in_person(self, request_id, **kwargs):
        """For whoever sent it: who signs next on this device."""
        sign_request = self._pan_in_person_request(request_id)
        return request.render("pan_sign.portal_in_person", {"document": sign_request})

    @http.route(
        "/pan_sign/in_person/<int:request_id>/<int:signer_id>",
        type="http",
        auth="user",
        website=True,
        methods=["POST"],
    )
    def pan_sign_hand_over(self, request_id, signer_id, **kwargs):
        sign_request = self._pan_in_person_request(request_id)
        signer = sign_request.signer_ids.filtered(lambda s: s.id == signer_id)
        user = request.env.user
        if not signer or not signer._pan_is_open():
            return request.redirect(f"/pan_sign/in_person/{request_id}")
        if signer.partner_id == user.partner_id:
            # Their own signature: nothing is handed over.
            signer._portal_ensure_token()
            return request.redirect(signer.access_url)
        signer = signer.with_user(SUPERUSER_ID)
        return request.redirect(
            signer._pan_open_in_person(signer.env["res.users"].browse(user.id))
        )

    @http.route(
        "/pan_sign/share/<int:share_id>/<string:access_token>",
        type="http",
        auth="public",
        website=True,
        sitemap=False,
        methods=["GET", "POST"],
    )
    def pan_sign_share(
        self, share_id, access_token, name="", email="", sent="", **kwargs
    ):
        """Anyone with this link asks for a copy, which comes by mail to be signed."""
        share = request.env["pan.sign.share"].sudo().browse(share_id).exists()
        if not share or not consteq(share.access_token, access_token):
            return self._pan_share_page(None)
        error = False
        if request.httprequest.method == "POST" and share.state == "open":
            error = self._pan_ask_copy(share, name, email)
            if not error:
                url = f"/pan_sign/share/{share_id}/{access_token}?sent=1"
                return request.redirect(url, code=303)
        return self._pan_share_page(
            share, sent=bool(sent), error=error, name=name, email=email
        )

    def _pan_ask_copy(self, share, name, email):
        try:
            # Google reCAPTCHA or Turnstile, when one of them is set up here.
            request.env["ir.http"]._verify_request_recaptcha_token("pan_sign_share")
        except UserError as error:
            return str(error)
        try:
            with request.env.cr.savepoint():
                return share._pan_ask(name, email)
        except UserError:
            # Such as a template somebody changed. Its words are for the sender.
            _logger.warning(
                "Public sign link %s: nothing sent", share.id, exc_info=True
            )
            return request.env._("This does not work now. Ask who gave you the link.")

    def _pan_share_page(self, share, **values):
        response = request.render(
            "pan_sign.portal_share", dict(values, share=share, no_header=True)
        )
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["Referrer-Policy"] = "same-origin"
        return response


class PanPortalSign(PortalSign):
    @http.route()
    def get_sign_oca_access(self, signer_id, access_token, **kwargs):
        try:
            signer = self._document_check_access(
                "sign.oca.request.signer", signer_id, access_token
            )
        except (AccessError, MissingError):
            return request.render("pan_sign.portal_closed", {"signer": None})
        if signer.signed_on:
            return request.render("pan_sign.portal_signed", {"signer": signer})
        if not signer._pan_is_open():
            return request.render("pan_sign.portal_closed", {"signer": signer})
        return super().get_sign_oca_access(signer_id, access_token, **kwargs)

    @http.route()
    def get_sign_oca_content_access(self, signer_id, access_token):
        """Cancelled, refused, expired or not their turn: the document is not shown."""
        signer = self._pan_signer(signer_id, access_token)
        sign_request = signer.request_id
        if not signer._pan_may_read():
            raise request.not_found()
        name = f"{sign_request.name.removesuffix('.pdf')}.pdf"
        return _pdf_response(name, sign_request._pan_document(), download=False)

    @http.route()
    def get_sign_oca_info_access(self, signer_id, access_token):
        signer = self._pan_signer(signer_id, access_token)
        if not signer._pan_is_open():
            raise request.not_found()
        return super().get_sign_oca_info_access(signer_id, access_token)

    @http.route()
    def get_sign_oca_sign_access(self, signer_id, access_token, items, **kwargs):
        """The page was open while a reminder went out with a new link: say so."""
        try:
            signer = self._document_check_access(
                "sign.oca.request.signer", signer_id, access_token
            )
        except (AccessError, MissingError) as error:
            raise UserError(
                request.env._(
                    "This link does not work any more, so nothing was signed. Open the link in the last mail you got about this document."
                )
            ) from error
        if not signer._pan_is_open():
            # Signed in another tab or with the answer lost on the way, cancelled,
            # expired: the page of the link says which, and so does the answer.
            answer = {"type": "ir.actions.act_url", "url": signer._pan_url()}
            try:
                signer._pan_check_open()
            except UserError as error:
                answer["pan_not_signed"] = str(error)
            return answer
        # What the signer showed for the extra step. sign_oca does not know of it.
        request.update_context(pan_extra=kwargs.pop("extra", None))
        return super().get_sign_oca_sign_access(
            signer_id, access_token, items, **kwargs
        )

    def get_sign_requests_domain(self, request):
        """Your own requests: whoever sees the list can sign what is in it."""
        return [
            ("request_id.state", "in", ("0_sent", "2_signed")),
            ("partner_id", "=", request.env.user.partner_id.id),
            ("pan_replaced_on", "=", False),
        ]

    def _get_my_sign_requests_searchbar_filters(self):
        filters = super()._get_my_sign_requests_searchbar_filters()
        _ = request.env._
        labels = {"all": _("All"), "sent": _("To sign"), "signed": _("Signed")}
        for name in filters.keys() & labels.keys():
            filters[name]["label"] = labels[name]
        return filters

    def _prepare_sign_portal_rendering_values(self, *args, **kwargs):
        values = super()._prepare_sign_portal_rendering_values(*args, **kwargs)
        _ = request.env._
        labels = {
            "state": _("Oldest request"),
            "reverse_state": _("Newest request"),
            "date": _("Newest"),
            "reverse_date": _("Oldest"),
        }
        sortings = values["searchbar_sortings"]
        for name in sortings.keys() & labels.keys():
            sortings[name]["label"] = labels[name]
        return values

    @http.route()
    def portal_download_signed(self, request_id, **kw):
        """The PDF is for a signer, or a user who can read the request."""
        sign_request = request.env["sign.oca.request"].browse(request_id).exists()
        if not sign_request:
            raise request.not_found()
        partner = request.env.user.partner_id
        own = sign_request.sudo().signer_ids.filtered(lambda s: s.partner_id == partner)
        may_read = any(signer._pan_may_read() for signer in own)
        if not may_read and not sign_request.has_access("read"):
            raise request.not_found()
        return _pdf_response(*sign_request.sudo()._pan_download())
