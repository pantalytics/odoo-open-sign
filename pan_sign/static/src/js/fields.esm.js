/** @odoo-module **/
/* global Event, document */
import {SignatureWindow, StampWindow} from "./signature_window.esm";
import {registry} from "@web/core/registry";
import {renderToElement} from "@web/core/utils/render";

const elements = registry.category("sign_oca");
const check = elements.get("check");
const text = elements.get("text");
const signature = elements.get("signature");

/** Tab goes from field to field, also when the next one is on another page. */
function tabToNext(parent, item, input) {
    input.addEventListener("keydown", (ev) => {
        if (ev.key !== "Tab" || ev.shiftKey) {
            return;
        }
        ev.preventDefault();
        const [next] = Object.values(parent.info.items)
            .filter(
                (i) => i.role_id === parent.info.role_id && i.tabindex > item.tabindex
            )
            .sort((a, b) => a.tabindex - b.tabindex);
        if (next && parent.items[next.id]) {
            input.blur();
            parent.items[next.id].dispatchEvent(new Event("focus_signature"));
        }
    });
}

const field = {
    change(value, parent, item) {
        item.value = value;
        parent.checkFilledAll();
    },
    check: (item) => Boolean(item.value),
};

/** Shown as it will be printed. The server prints what it sent, not what is here. */
function readOnly(item) {
    const shown = document.createElement("div");
    shown.className = "o_pan_sign_value";
    shown.style.textAlign = item.pan_align || "left";
    shown.textContent = item.value || "";
    return shown;
}

elements.add(
    "text",
    {
        ...text,
        generate(parent, item, signatureItem) {
            if (item.pan_read_only) {
                return readOnly(item);
            }
            const input = text.generate.call(this, parent, item, signatureItem);
            input.style.textAlign = item.pan_align || "left";
            return input;
        },
    },
    {force: true}
);

elements.add("pan_textarea", {
    ...field,
    generate(parent, item, signatureItem) {
        if (item.pan_read_only) {
            return readOnly(item);
        }
        const input = renderToElement("pan_sign.field_textarea", {item});
        input.value = item.value || "";
        input.style.textAlign = item.pan_align || "left";
        // Kept with each letter: the viewer may draw the page again while typing.
        input.addEventListener("input", () => this.change(input.value, parent, item));
        signatureItem[0].addEventListener("focus_signature", () => input.focus());
        tabToNext(parent, item, input);
        return input;
    },
});

elements.add("pan_selection", {
    ...field,
    generate(parent, item, signatureItem) {
        const input = renderToElement("pan_sign.field_selection", {item});
        input.value = item.value || "";
        input.style.textAlign = item.pan_align || "left";
        input.addEventListener("change", () =>
            this.change(input.value || false, parent, item)
        );
        signatureItem[0].addEventListener("focus_signature", () => input.focus());
        tabToNext(parent, item, input);
        return input;
    },
});

elements.add("pan_radio", {
    ...field,
    /** One of the buttons of a choice; again on the same one takes it back. */
    generate(parent, item, signatureItem) {
        const input = renderToElement("pan_sign.field_radio", {item});
        input.checked = Boolean(item.value);
        input.addEventListener("click", () => {
            const chosen = !item.value;
            for (const other of Object.values(parent.info.items)) {
                if (
                    other.field_type === "pan_radio" &&
                    other.pan_group === item.pan_group
                ) {
                    other.value = false;
                }
            }
            input.checked = chosen;
            this.change(chosen, parent, item);
        });
        input.addEventListener("change", () => {
            // The arrow keys choose without a click.
            if (input.checked && !item.value) {
                input.click();
            }
        });
        signatureItem[0].addEventListener("focus_signature", () => input.focus());
        tabToNext(parent, item, input);
        return input;
    },
});

elements.add("pan_strikethrough", {
    ...field,
    generate(parent, item, signatureItem) {
        const input = renderToElement("pan_sign.field_strikethrough", {item});
        const show = () => {
            input.setAttribute("aria-pressed", item.value ? "true" : "false");
            const lines = Array.from({length: item.pan_lines || 1}, () => {
                const line = document.createElement("span");
                return line;
            });
            input.replaceChildren(...(item.value ? lines : []));
        };
        show();
        input.addEventListener("click", () => {
            this.change(!item.value, parent, item);
            show();
        });
        signatureItem[0].addEventListener("focus_signature", () => input.focus());
        tabToNext(parent, item, input);
        return input;
    },
});

elements.add("pan_stamp", {
    ...field,
    generate(parent, item, signatureItem) {
        const input = renderToElement("pan_sign.field_stamp", {
            item,
            picture: (item.value || "").startsWith("data:"),
        });
        input.style.textAlign = item.pan_align || "left";
        const open = () =>
            parent.dialogService.add(StampWindow, {
                value: item.value || item.pan_value || "",
                confirm: (value) => {
                    item.value = value;
                    parent.postIframeField(item);
                    parent.checkFilledAll();
                },
            });
        input.addEventListener("click", open);
        signatureItem[0].addEventListener("focus_signature", open);
        return input;
    },
});

/** Only the signer ticks a box: the guide goes to it and leaves it as it is. */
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

/** A signature or initials. The next empty field takes what the signer made for the
    first; a colleague finds back what they made for an earlier document. */
function drawn(options, kind) {
    return {
        ...signature,
        uploadSignature(parent, item, signatureItem, data) {
            signature.uploadSignature.call(this, parent, item, signatureItem, data);
            parent.panMade = {...parent.panMade, [kind]: item.value};
        },
        generate(parent, item, signatureItem) {
            const input = signature.generate.call(this, parent, item, signatureItem);
            if (item.role_id !== parent.info.role_id) {
                return input;
            }
            signatureItem[0].classList.add(`o_pan_type_${kind}`);
            if (!item.value) {
                input.textContent = item.placeholder || item.name;
            }
            const open = (ev) => {
                ev.preventDefault();
                ev.stopImmediatePropagation();
                const made = parent.panMade && parent.panMade[kind];
                if (made && !item.value) {
                    this.uploadSignature(parent, item, signatureItem, {
                        signatureImage: made,
                    });
                    return;
                }
                const kept = parent.info.pan_sign && parent.info.pan_sign.kept;
                parent.dialogService.add(SignatureWindow, {
                    nameAndSignatureProps: {
                        fontColor: "DarkBlue",
                        ...options,
                        ...(kept && kept[kind] ? {mode: "draw"} : {}),
                    },
                    defaultName: parent.info.partner.name || "",
                    kept: (kept && kept[kind]) || "",
                    uploadSignature: (data) =>
                        this.uploadSignature(parent, item, signatureItem, data),
                });
            };
            input.addEventListener("click", open, true);
            signatureItem[0].addEventListener("focus_signature", open, true);
            return input;
        },
    };
}

elements.add("signature", drawn({}, "signature"), {force: true});
elements.add(
    "pan_initial",
    drawn({signatureType: "initial", displaySignatureRatio: 2}, "pan_initial")
);
