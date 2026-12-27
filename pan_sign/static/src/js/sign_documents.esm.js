/** @odoo-module **/
import {SignOcaPdfPortal} from "@sign_oca/components/sign_oca_pdf_portal/sign_oca_pdf_portal.esm";
import {patch} from "@web/core/utils/patch";

patch(SignOcaPdfPortal.prototype, {
    /** The documents that are signed together, when there is more than one. */
    get panDocuments() {
        return (this.info && this.info.pan_sign && this.info.pan_sign.documents) || [];
    },
    panShowDocument(doc) {
        const viewer = this.iframe.el.contentWindow.PDFViewerApplication;
        if (viewer && viewer.pdfViewer) {
            viewer.pdfViewer.scrollPageIntoView({pageNumber: doc.page});
        }
    },
});
