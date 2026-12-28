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
const TEXTS = ["text", "pan_textarea"];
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
            if (item.role_id !== this.info.role_id || !TEXTS.includes(item.field_type)) {
                continue;
            }
            if (item.pan_value) {
                // Read from Odoo when it was sent.
                item.value = item.value || item.pan_value;
            } else if (item.pan_read_only && item.default_value !== "pan_date") {
                // There was nothing to read, and that is what is signed.
                continue;
            } else if (unprintable.includes(item.default_value)) {
                // The document cannot print it: left empty for the signer to type.
                item.default_value = false;
                this.info.pan_sign.type_yourself = true;
            } else if (item.default_value && !item.value) {
                item.value = this.info.partner[item.default_value] || false;
            }
        }
    },
    /** pdf.js draws the first page again after the phone was turned, the zoom changed or
        the signer was far down. sign_oca starts over then, and each start makes "Next"
        open one more window. Only what is gone has to come back. */
    postIframeFields() {
        if (!this.navigator) {
            return super.postIframeFields(...arguments);
        }
        const viewer = this.iframe.el.contentDocument;
        const marker = viewer.createElement("div");
        marker.className = "o_sign_oca_ready";
        viewer.getElementsByClassName("page")[0].append(marker);
        for (const item of Object.values(this.info.items)) {
            const field = this.items[item.id];
            if (!field || !field.isConnected) {
                this.postIframeField(item);
            }
        }
    },
    /** A module with an extra step asks for it here. `step` is what the server said,
        `send(answer)` signs again with the answer and gives back the next step or the
        action of who signed. Returns that action, or false when the signer stops. */
    async panExtraStep(step) {
        throw new Error(`No page for the extra step ${step.method}`);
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
            const send = (extra) =>
                this.rpc(`/sign_oca/sign/${this.signer_id}/${this.access_token}`, {
                    items: this.info.items,
                    latitude: coords.latitude,
                    longitude: coords.longitude,
                    ...(extra ? {extra} : {}),
                });
            let action = await send();
            if (action && action.pan_extra) {
                // Not signed yet: this signer has an extra step.
                action = await this.panExtraStep(action.pan_extra, send);
                if (!action) {
                    button.disabled = false;
                    return;
                }
            }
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
