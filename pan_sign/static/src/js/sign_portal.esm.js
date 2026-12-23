/** @odoo-module **/
/* global document, window */
import {SignOcaPdfPortal} from "@sign_oca/components/sign_oca_pdf_portal/sign_oca_pdf_portal.esm";
import {patch} from "@web/core/utils/patch";

// Form fields of the PDF itself are shown as they are: what is typed in them on the
// screen would not be in the signed document.
const SHOW_ONLY = 1;
// The browser asks whether the page may know the location. Who leaves that question
// open still signs, without a location.
const LOCATION_WAIT = 8000;
document.addEventListener("webviewerloaded", (ev) => {
    ev.detail.source.PDFViewerApplicationOptions.set("annotationMode", SHOW_ONLY);
});
// Back after signing brings the page as it was: ask what the request is now.
window.addEventListener("pageshow", (ev) => {
    if (ev.persisted) {
        window.location.reload();
    }
});

patch(SignOcaPdfPortal.prototype, {
    /** Fill in what is known: the signer reads it and only has to sign. */
    async willStart() {
        await super.willStart(...arguments);
        const unprintable = (this.info.pan_sign && this.info.pan_sign.unprintable) || [];
        for (const item of Object.values(this.info.items)) {
            if (item.role_id !== this.info.role_id || item.field_type !== "text") {
                continue;
            }
            if (unprintable.includes(item.default_value)) {
                // The document cannot print it: left empty for the signer to type.
                item.default_value = false;
                this.info.pan_sign.type_yourself = true;
            } else if (item.default_value && !item.value) {
                item.value = this.info.partner[item.default_value] || false;
            }
        }
    },
    /** An error, such as a signature that cannot be read, leaves the button usable. */
    async _onClickSign(ev) {
        const button = ev.target;
        button.disabled = true;
        try {
            const position = await Promise.race([
                this.getLocation(),
                new Promise((resolve) => setTimeout(resolve, LOCATION_WAIT)),
            ]);
            const coords = (position && position.coords) || {};
            const action = await this.rpc(
                `/sign_oca/sign/${this.signer_id}/${this.access_token}`,
                {
                    items: this.info.items,
                    latitude: coords.latitude,
                    longitude: coords.longitude,
                }
            );
            if (action && action.url) {
                window.location = action.url;
            } else {
                window.location.reload();
            }
        } catch (error) {
            button.disabled = false;
            throw error;
        }
    },
});
