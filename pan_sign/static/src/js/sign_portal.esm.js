/** @odoo-module **/
import {SignOcaPdfPortal} from "@sign_oca/components/sign_oca_pdf_portal/sign_oca_pdf_portal.esm";
import {patch} from "@web/core/utils/patch";

patch(SignOcaPdfPortal.prototype, {
    /** Fill in what is known: the signer reads it and only has to sign. */
    async willStart() {
        await super.willStart(...arguments);
        for (const item of Object.values(this.info.items)) {
            if (
                item.role_id === this.info.role_id &&
                item.field_type === "text" &&
                item.default_value &&
                !item.value
            ) {
                item.value = this.info.partner[item.default_value] || false;
            }
        }
    },
    /** An error, such as a signature that cannot be read, leaves the button usable. */
    async _onClickSign(ev) {
        const button = ev.target;
        button.disabled = true;
        try {
            const position = await this.getLocation();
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
