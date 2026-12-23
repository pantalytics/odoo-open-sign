/** @odoo-module **/
import {registry} from "@web/core/registry";

const elements = registry.category("sign_oca");
const check = elements.get("check");
const signature = elements.get("signature");

/** Only the signer ticks a box: "Next" goes to it and leaves it as it is. */
elements.add(
    "check",
    {
        ...check,
        generate(parent, item, signatureItem) {
            const input = check.generate.call(this, parent, item, signatureItem);
            const byHand = (ev) => {
                if (!ev.isTrusted) {
                    ev.stopImmediatePropagation();
                    input.checked = Boolean(item.value);
                }
            };
            input.addEventListener("change", byHand, true);
            return input;
        },
    },
    {force: true}
);

/** The next empty signature field takes the signature the signer made for the first. */
elements.add(
    "signature",
    {
        ...signature,
        uploadSignature(parent, item, signatureItem, data) {
            signature.uploadSignature.call(this, parent, item, signatureItem, data);
            parent.panSignature = item.value;
        },
        generate(parent, item, signatureItem) {
            const input = signature.generate.call(this, parent, item, signatureItem);
            if (item.role_id !== parent.info.role_id) {
                return input;
            }
            const reuse = (ev) => {
                if (parent.panSignature && !item.value) {
                    ev.preventDefault();
                    ev.stopImmediatePropagation();
                    this.uploadSignature(parent, item, signatureItem, {
                        signatureImage: parent.panSignature,
                    });
                }
            };
            input.addEventListener("click", reuse, true);
            signatureItem[0].addEventListener("focus_signature", reuse, true);
            return input;
        },
    },
    {force: true}
);
