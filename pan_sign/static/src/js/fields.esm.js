/** @odoo-module **/
/* global Event, document */
import {SignatureWindow, StampWindow} from "./signature_window.esm";
import {registry} from "@web/core/registry";
import {renderToElement} from "@web/core/utils/render";

const elements = registry.category("sign_oca");
const check = elements.get("check");
const text = elements.get("text");
const signature = elements.get("signature");

// A finger needs this many pixels around the middle of a box, however small it is printed.
const REACH = 12;
// The second tap of a double tap comes within this many milliseconds.
const DOUBLE_TAP = 600;
const NOT_BESIDE =
    ".o_sign_oca_field, .o_sign_sign_item_navigator, .o_sign_sign_item_navline, a, button";

/** A tap just beside a small box is for that box. What is under the finger itself comes
    first, and of two boxes the nearest one. */
function reachable(input, page) {
    input.classList.add("o_pan_reach");
    if (page.panReach) {
        return;
    }
    page.panReach = true;
    page.addEventListener("click", (ev) => {
        if (!ev.isTrusted || ev.target.closest(NOT_BESIDE)) {
            return;
        }
        let nearest = null;
        let least = Infinity;
        for (const box of page.querySelectorAll(".o_pan_reach")) {
            const {left, top, width, height} = box.getBoundingClientRect();
            const x = Math.abs(ev.clientX - left - width / 2);
            const y = Math.abs(ev.clientY - top - height / 2);
            const inside =
                x <= Math.max(width / 2, REACH) && y <= Math.max(height / 2, REACH);
            if (inside && Math.hypot(x, y) < least) {
                nearest = box;
                least = Math.hypot(x, y);
            }
        }
        if (nearest) {
            nearest.panByHand = true;
            nearest.click();
            nearest.panByHand = false;
        }
    });
}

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
    /** One of the buttons of a choice; again on the same one takes it back, when the
        choice may be left out and it is not the second tap of a double tap. */
    generate(parent, item, signatureItem) {
        const input = renderToElement("pan_sign.field_radio", {item});
        input.checked = Boolean(item.value);
        let chosenAt = 0;
        input.addEventListener("click", () => {
            if (item.value && (item.required || Date.now() - chosenAt < DOUBLE_TAP)) {
                input.checked = true;
                return;
            }
            const chosen = !item.value;
            chosenAt = Date.now();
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
        reachable(input, signatureItem[0].ownerDocument);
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
                if (!ev.isTrusted && !input.panByHand) {
                    ev.stopImmediatePropagation();
                    input.checked = Boolean(item.value);
                }
            };
            input.addEventListener("change", byHand, true);
            reachable(input, signatureItem[0].ownerDocument);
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
