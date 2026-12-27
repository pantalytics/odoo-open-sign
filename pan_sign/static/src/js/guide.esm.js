/** @odoo-module **/
/* global Event */
import {SignOcaPdfPortal} from "@sign_oca/components/sign_oca_pdf_portal/sign_oca_pdf_portal.esm";
import {_t} from "@web/core/l10n/translation";
import {patch} from "@web/core/utils/patch";
import {registry} from "@web/core/registry";

const elements = registry.category("sign_oca");

function tipOf(item) {
    if (item.pan_tip) {
        return item.pan_tip;
    }
    return (
        {
            signature: _t("Sign here"),
            pan_initial: _t("Initial here"),
            pan_stamp: _t("Stamp here"),
            pan_selection: _t("Choose"),
            pan_radio: _t("Choose"),
            check: _t("Tick"),
        }[item.field_type] || _t("Fill in")
    );
}

function filled(item, all) {
    if (item.field_type === "pan_radio") {
        return all.some(
            (other) =>
                other.field_type === "pan_radio" &&
                other.pan_group === item.pan_group &&
                other.value
        );
    }
    return elements.get(item.field_type).check(item);
}

patch(SignOcaPdfPortal.prototype, {
    /** What the signer still has to do, in the order of the document. */
    get panMissing() {
        const all = Object.values(this.info.items);
        const groups = new Set();
        return all
            .filter(
                (item) =>
                    item.role_id === this.info.role_id &&
                    item.required &&
                    !filled(item, all)
            )
            .sort(
                (a, b) =>
                    a.page - b.page ||
                    a.position_y - b.position_y ||
                    a.position_x - b.position_x
            )
            .filter((item) => {
                const again = item.pan_group && groups.has(item.pan_group);
                groups.add(item.pan_group);
                return !again;
            });
    },
    checkFilledAll() {
        this.to_sign_update = this.panMissing.length === 0;
        this.checkToSign();
        this.panShowGuide();
    },
    panGuide() {
        const viewer = this.iframe && this.iframe.el && this.iframe.el.contentDocument;
        const one = (name) => viewer && viewer.getElementsByClassName(name)[0];
        return {
            button: one("o_sign_sign_item_navigator"),
            line: one("o_sign_sign_item_navline"),
        };
    },
    panShowGuide() {
        const {button, line} = this.panGuide();
        if (!button || !line) {
            return;
        }
        const missing = this.panMissing;
        const at = missing.find((item) => item.id === this.panAt);
        button.textContent = at
            ? tipOf(at)
            : this.panStarted
              ? _t("Next")
              : _t("Click to start");
        for (const part of [button, line]) {
            part.classList.toggle("o_pan_sign_done", !missing.length);
        }
    },
    /** To the next field that has to be filled in and is not. */
    async panNext() {
        if (this.panGoing) {
            return;
        }
        this.panGoing = true;
        try {
            const missing = this.panMissing;
            const now = missing.findIndex((item) => item.id === this.panAt);
            const item = missing[(now + 1) % missing.length];
            const el = item && (await this.getLiveItemElement(item.id));
            if (!el) {
                return;
            }
            this.panStarted = true;
            this.panAt = item.id;
            const viewer = this.iframe.el.contentDocument;
            for (const other of viewer.querySelectorAll(".ui-selected")) {
                other.classList.remove("ui-selected");
            }
            el.scrollIntoView({behavior: "smooth", block: "center", inline: "nearest"});
            let before = NaN;
            for (let i = 0; i < 40; i++) {
                const {top} = el.getBoundingClientRect();
                if (top === before) {
                    break;
                }
                before = top;
                await new Promise((resolve) => setTimeout(resolve, 50));
            }
            // The viewer may have drawn the page again on the way.
            const live = this.items[item.id];
            const {top, height} = live.getBoundingClientRect();
            const {button, line} = this.panGuide();
            const middle = top + height / 2;
            button.style.top = `${Math.max(0, middle - button.offsetHeight / 2)}px`;
            line.style.top = `${middle - line.offsetHeight}px`;
            live.classList.add("ui-selected");
            this.panShowGuide();
            live.dispatchEvent(new Event("focus_signature"));
        } finally {
            this.panGoing = false;
        }
    },
    /** Instead of the one of sign_oca, which walks through all fields once and ticks
        boxes on the way. */
    navigate() {
        const {button} = this.panGuide();
        if (!this.navigator) {
            button.setAttribute("role", "button");
            button.addEventListener("click", () => this.panNext());
        }
        this.navigator = {goToNextSignItem: () => this.panNext()};
        this.panShowGuide();
    },
});
