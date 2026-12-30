/** @odoo-module **/
/* global document */
import {Component, onWillUnmount, useState} from "@odoo/owl";
import {Dialog} from "@web/core/dialog/dialog";
import SignOcaConfigure from "@sign_oca/components/sign_oca_configure/sign_oca_configure.esm";
import SignOcaPdfCommon from "@sign_oca/components/sign_oca_pdf_common/sign_oca_pdf_common.esm";
import {_t} from "@web/core/l10n/translation";
import {patch} from "@web/core/utils/patch";
import {renderToElement} from "@web/core/utils/render";

const TEXTS = ["text", "pan_textarea"];
const ALIGNED = [...TEXTS, "pan_selection", "pan_stamp"];
const WITHOUT_PLACEHOLDER = ["check", "pan_radio", "pan_strikethrough"];
// Of a field that is copied. The server gives the copy its number.
const COPIED = [
    "field_id",
    "height",
    "page",
    "pan_align",
    "pan_group",
    "pan_options",
    "pan_read_only",
    "placeholder",
    "position_x",
    "position_y",
    "required",
    "role_id",
    "width",
];
// How far the mouse goes before a click is a drag, in pixels.
const DRAG = 4;
const SMALLEST = 0.8;

const between = (low, value, high) => Math.max(low, Math.min(high, value));

export class FieldWindow extends Component {
    static template = "pan_sign.FieldWindow";
    static components = {Dialog};
    static props = {
        item: Object,
        roles: Array,
        canBeReadOnly: Boolean,
        close: Function,
        save: Function,
        remove: Function,
        duplicate: Function,
        addOption: Function,
        everyPage: Function,
    };
    setup() {
        const {item} = this.props;
        this.type = item.field_type;
        this.state = useState({
            role_id: item.role_id,
            required: Boolean(item.required),
            pan_read_only: Boolean(item.pan_read_only),
            placeholder: item.placeholder || "",
            pan_align: item.pan_align || "left",
            pan_options: (item.pan_options || []).join("\n"),
        });
        this.aligns = [
            ["left", "fa-align-left", _t("Left")],
            ["center", "fa-align-center", _t("Center")],
            ["right", "fa-align-right", _t("Right")],
        ];
    }
    get shows() {
        return {
            required: this.type !== "pan_strikethrough",
            readOnly: TEXTS.includes(this.type) && this.props.canBeReadOnly,
            placeholder: !WITHOUT_PLACEHOLDER.includes(this.type),
            align: ALIGNED.includes(this.type),
            options: this.type === "pan_selection",
            choice: this.type === "pan_radio",
            initial: this.type === "pan_initial",
        };
    }
    values() {
        const {shows, state} = this;
        const vals = {role_id: parseInt(state.role_id, 10)};
        if (shows.required) {
            vals.required = state.required;
        }
        if (shows.readOnly) {
            vals.pan_read_only = state.pan_read_only;
        }
        if (shows.placeholder) {
            vals.placeholder = state.placeholder.trim();
        }
        if (shows.align) {
            vals.pan_align = state.pan_align;
        }
        if (shows.options) {
            vals.pan_options = state.pan_options;
        }
        return vals;
    }
    async onSave() {
        await this.props.save(this.values());
        this.props.close();
    }
    async then(action) {
        await this.props.save(this.values());
        await action();
        this.props.close();
    }
    async onRemove() {
        await this.props.remove();
        this.props.close();
    }
}

patch(SignOcaConfigure.prototype, {
    setup() {
        super.setup(...arguments);
        this.pan = useState({placing: false, role: false, selected: [], copied: []});
        const onKeydown = (ev) => this.panKeydown(ev);
        this.panOnKeydown = onKeydown;
        document.addEventListener("keydown", onKeydown);
        onWillUnmount(() => document.removeEventListener("keydown", onKeydown));
    },
    async willStart() {
        await super.willStart(...arguments);
        const used = Object.values(this.info.items).map((item) => item.role_id);
        this.pan.role = used[0] || (this.info.roles[0] && this.info.roles[0].id);
    },

    // -- the server ---------------------------------------------------------

    panCall(method, ...args) {
        return this.orm.call(this.model, method, [[this.res_id], ...args]);
    },
    /** Show what the server made of them. */
    panShow(items) {
        for (const item of items) {
            this.info.items[item.id] = item;
            this.postIframeField(item);
        }
    },
    async panAdd(vals, everyPage = false) {
        const items = await this.panCall("pan_add_items", vals, everyPage);
        this.panShow(items);
        return items;
    },
    async panUpdate(changes) {
        this.panShow(await this.panCall("pan_update_items", changes));
    },
    async panRemove(ids) {
        const gone = await this.panCall("pan_delete_items", ids);
        for (const id of gone) {
            delete this.info.items[id];
            if (this.items[id]) {
                this.items[id].remove();
                delete this.items[id];
            }
        }
        this.panSelect([]);
    },

    // -- several at once ----------------------------------------------------

    panSelect(ids) {
        this.pan.selected = ids;
        for (const [id, el] of Object.entries(this.items)) {
            el.classList.toggle("o_pan_selected", ids.includes(parseInt(id, 10)));
        }
    },
    panItems(ids) {
        return ids.map((id) => this.info.items[id]).filter(Boolean);
    },
    panCopies(ids) {
        return this.panItems(ids).map((item) =>
            Object.fromEntries(
                COPIED.filter((k) => k in item).map((k) => [k, item[k]])
            )
        );
    },
    panCopy() {
        if (this.pan.selected.length) {
            this.pan.copied = this.panCopies(this.pan.selected);
        }
    },
    /** On the page that is shown: in the same place, or next to it on the same page. */
    async panPaste(copies = this.pan.copied, page = this.panPage()) {
        if (!copies.length) {
            return;
        }
        const first = Math.min(...copies.map((item) => item.page));
        const pages = this.iframe.el.contentDocument.getElementsByClassName("page");
        const used = Object.values(this.info.items);
        const vals = copies.map((item) => {
            const to = Math.min(pages.length, item.page - first + page);
            const taken = used.some(
                (other) =>
                    other.page === to &&
                    Math.abs(other.position_x - item.position_x) < 0.5 &&
                    Math.abs(other.position_y - item.position_y) < 0.5
            );
            const step = taken ? 2 : 0;
            return {
                ...item,
                page: to,
                position_x: between(0, item.position_x + step, 100 - item.width),
                position_y: between(0, item.position_y + step, 100 - item.height),
            };
        });
        const items = await this.panAdd(vals);
        this.panSelect(items.map((item) => item.id));
    },
    panDuplicate(ids = this.pan.selected) {
        const copies = this.panCopies(ids);
        return copies.length
            ? this.panPaste(copies, Math.min(...copies.map((item) => item.page)))
            : false;
    },
    panPage() {
        const viewer = this.iframe.el.contentWindow.PDFViewerApplication;
        return (viewer && viewer.page) || 1;
    },
    panKeydown(ev) {
        const target = ev.target;
        if (
            document.querySelector(".modal") ||
            (target.closest && target.closest("input, textarea, select"))
        ) {
            return;
        }
        const key = ev.key.toLowerCase();
        const command = ev.ctrlKey || ev.metaKey;
        const actions = {
            escape: () => {
                this.pan.placing = false;
                this.panCloseMenu();
                this.panSelect([]);
            },
        };
        if (this.pan.selected.length) {
            actions.delete = () => this.panRemove([...this.pan.selected]);
            actions.backspace = actions.delete;
            if (command) {
                actions.c = () => this.panCopy();
                actions.d = () => this.panDuplicate();
            }
        }
        if (command && this.pan.copied.length) {
            actions.v = () => this.panPaste();
        }
        if (actions[key]) {
            ev.preventDefault();
            actions[key]();
        }
    },

    // -- placing ------------------------------------------------------------

    panPlaceNext(type, everyPage = false) {
        const again =
            this.pan.placing &&
            this.pan.placing.id === type.id &&
            this.pan.placing.everyPage === everyPage;
        this.pan.placing = again
            ? false
            : {id: type.id, size: type.size, everyPage, key: `${type.id}${everyPage}`};
    },
    /** What can be placed. Initials go on one page or on all. */
    get panTypes() {
        return this.info.fields.flatMap((type) =>
            type.field_type === "pan_initial"
                ? [
                      {type, name: type.name, everyPage: false},
                      {
                          type,
                          name: _t("%s on every page", type.name),
                          everyPage: true,
                      },
                  ]
                : [{type, name: type.name, everyPage: false}]
        );
    },
    async panPlace({id, size, everyPage}, page, x, y) {
        const [width, height] = size;
        const items = await this.panAdd(
            [
                {
                    field_id: id,
                    role_id: parseInt(this.pan.role, 10),
                    page: parseInt(page.dataset.pageNumber, 10),
                    position_x: between(0, x, 100 - width),
                    position_y: between(0, y, 100 - height),
                    width,
                    height,
                },
            ],
            everyPage
        );
        this.panSelect(items.map((item) => item.id));
        if (items[0].field_type === "pan_selection") {
            // Without options nobody can choose.
            this.panOpen(items[0]);
        }
    },
    panCloseMenu() {
        if (this.panMenu) {
            this.panMenu.remove();
            this.panMenu = undefined;
        }
    },
    panOpenMenu(page, ev) {
        this.panCloseMenu();
        const [x, y] = this.panPoint(page, ev);
        const entries = this.panTypes.map(({type, name, everyPage}) => ({
            name,
            run: () => this.panPlace({...type, everyPage}, page, x, y),
        }));
        if (this.pan.copied.length) {
            const number = parseInt(page.dataset.pageNumber, 10);
            entries.push({
                name: _t("Paste"),
                run: () => this.panPaste(this.pan.copied, number),
            });
        }
        this.panMenu = renderToElement("pan_sign.editor_menu", {entries, x, y});
        this.panMenu.addEventListener("click", (click) => {
            const entry = entries[click.target.dataset.entry];
            if (entry) {
                this.panCloseMenu();
                entry.run();
            }
        });
        page.append(this.panMenu);
        // Near the bottom of what is shown it opens upwards.
        const {bottom, height} = this.panMenu.getBoundingClientRect();
        if (bottom > this.iframe.el.clientHeight) {
            this.panMenu.style.marginTop = `-${Math.min(height, ev.clientY - 40)}px`;
        }
    },
    /** Where the mouse is, in percent of the page. */
    panPoint(page, ev) {
        const box = page.getBoundingClientRect();
        return [
            between(0, ((ev.clientX - box.x) * 100) / box.width, 100),
            between(0, ((ev.clientY - box.y) * 100) / box.height, 100),
        ];
    },
    panOpen(item) {
        const type = this.info.fields.find((field) => field.id === item.field_id);
        this.dialogService.add(FieldWindow, {
            item,
            roles: this.info.roles,
            canBeReadOnly: Boolean(item.pan_read_only || (type && type.filled)),
            save: (vals) => this.panUpdate({[item.id]: vals}),
            remove: () => this.panRemove([item.id]),
            duplicate: () => this.panDuplicate([item.id]),
            addOption: async () =>
                this.panShow(await this.panCall("pan_add_option", item.id)),
            everyPage: async () => {
                const [copy] = this.panCopies([item.id]);
                const pages =
                    this.iframe.el.contentDocument.getElementsByClassName("page");
                await this.panAdd(
                    Array.from(pages, (_page, i) => ({...copy, page: i + 1})).filter(
                        (vals) => vals.page !== copy.page
                    )
                );
            },
        });
    },

    // -- on the pages -------------------------------------------------------

    postIframeFields() {
        SignOcaPdfCommon.prototype.postIframeFields.apply(this, arguments);
        const viewer = this.iframe.el.contentDocument;
        if (this.panListens === viewer) {
            return;
        }
        this.panListens = viewer;
        viewer.addEventListener("keydown", this.panOnKeydown);
        viewer.addEventListener("contextmenu", (ev) => {
            const page = ev.target.closest(".page");
            if (page) {
                ev.preventDefault();
                this.panOpenMenu(page, ev);
            }
        });
        viewer.addEventListener("pointerdown", (ev) => {
            if (this.panMenu && !this.panMenu.contains(ev.target)) {
                this.panCloseMenu();
            }
            const page = ev.target.closest(".page");
            if (!page || ev.button !== 0 || ev.target.closest(".o_pan_menu")) {
                return;
            }
            const el = ev.target.closest(".o_sign_oca_field");
            if (el) {
                this.panGrab(ev, page, el);
            } else if (this.pan.placing) {
                const placing = this.pan.placing;
                this.pan.placing = false;
                ev.preventDefault();
                this.panPlace(placing, page, ...this.panPoint(page, ev));
            } else if (ev.pointerType === "mouse") {
                this.panSelectArea(ev, page);
            }
        });
        // The viewer has text to select, which gets in the way of dragging.
        viewer.addEventListener("mousedown", (ev) => {
            if (ev.target.closest(".page")) {
                ev.preventDefault();
            }
        });
    },
    /** Follow the pointer until it is let go, wherever that is. */
    panFollow(ev, move, end) {
        const viewer = this.iframe.el.contentDocument;
        const stop = (last) => {
            viewer.removeEventListener("pointermove", move);
            viewer.removeEventListener("pointerup", stop);
            viewer.removeEventListener("pointercancel", stop);
            end(last);
        };
        viewer.addEventListener("pointermove", move);
        viewer.addEventListener("pointerup", stop);
        viewer.addEventListener("pointercancel", stop);
        const holder = ev.target;
        if (holder.setPointerCapture) {
            holder.setPointerCapture(ev.pointerId);
        }
    },
    /** A field: drag it, with all that are selected, or its corner; or click on it. */
    panGrab(ev, page, el) {
        ev.preventDefault();
        const id = parseInt(el.dataset.field, 10);
        const several = ev.shiftKey || ev.ctrlKey || ev.metaKey;
        const resizes = Boolean(ev.target.closest(".o_sign_oca_resize"));
        const {selected} = this.pan;
        const ids = !resizes && selected.includes(id) ? [...selected] : [id];
        const box = page.getBoundingClientRect();
        const items = this.panItems(ids);
        const start = Object.fromEntries(items.map((item) => [item.id, {...item}]));
        const limits = {
            left: Math.min(...items.map((i) => i.position_x)),
            top: Math.min(...items.map((i) => i.position_y)),
            right: Math.min(...items.map((i) => 100 - i.position_x - i.width)),
            bottom: Math.min(...items.map((i) => 100 - i.position_y - i.height)),
        };
        let changes = null;
        const move = (now) => {
            const far = Math.hypot(now.clientX - ev.clientX, now.clientY - ev.clientY);
            if (!changes && far < DRAG) {
                return;
            }
            changes = {};
            const right = ((now.clientX - ev.clientX) * 100) / box.width;
            const down = ((now.clientY - ev.clientY) * 100) / box.height;
            for (const item of items) {
                const was = start[item.id];
                const vals = resizes
                    ? {
                          width: between(
                              SMALLEST,
                              was.width + right,
                              100 - was.position_x
                          ),
                          height: between(
                              SMALLEST,
                              was.height + down,
                              100 - was.position_y
                          ),
                      }
                    : {
                          position_x:
                              was.position_x +
                              between(
                                  -limits.left,
                                  right,
                                  Math.max(limits.right, -limits.left)
                              ),
                          position_y:
                              was.position_y +
                              between(
                                  -limits.top,
                                  down,
                                  Math.max(limits.bottom, -limits.top)
                              ),
                      };
                for (const key in vals) {
                    vals[key] = between(0, Math.round(vals[key] * 1000) / 1000, 100);
                }
                changes[item.id] = vals;
                Object.assign(item, vals);
                const {style} = this.items[item.id];
                style.left = `${item.position_x}%`;
                style.top = `${item.position_y}%`;
                style.width = `${item.width}%`;
                style.height = `${item.height}%`;
            }
        };
        this.panFollow(ev, move, () => {
            if (changes) {
                if (!ids.includes(id) || !selected.includes(id)) {
                    this.panSelect(ids);
                }
                this.panUpdate(changes);
            } else if (several) {
                this.panSelect(
                    selected.includes(id)
                        ? selected.filter((other) => other !== id)
                        : [...selected, id]
                );
            } else {
                this.panSelect([id]);
                this.panOpen(this.info.items[id]);
            }
        });
    },
    /** Select what is in the area that is drawn on a page. */
    panSelectArea(ev, page) {
        const [x, y] = this.panPoint(page, ev);
        const area = document.createElement("div");
        area.className = "o_pan_area";
        let found = [];
        const move = (now) => {
            const [x2, y2] = this.panPoint(page, now);
            const box = [Math.min(x, x2), Math.min(y, y2), Math.max(x, x2), Math.max(y, y2)];
            if (!area.isConnected) {
                page.append(area);
            }
            area.style.left = `${box[0]}%`;
            area.style.top = `${box[1]}%`;
            area.style.width = `${box[2] - box[0]}%`;
            area.style.height = `${box[3] - box[1]}%`;
            const number = parseInt(page.dataset.pageNumber, 10);
            found = Object.values(this.info.items)
                .filter(
                    (item) =>
                        item.page === number &&
                        item.position_x < box[2] &&
                        item.position_x + item.width > box[0] &&
                        item.position_y < box[3] &&
                        item.position_y + item.height > box[1]
                )
                .map((item) => item.id);
        };
        this.panFollow(ev, move, () => {
            area.remove();
            this.panSelect(found);
        });
    },
    postIframeField(item) {
        const el = SignOcaPdfCommon.prototype.postIframeField.apply(this, arguments);
        const roles = this.info.roles.map((role) => role.id);
        const used = [
            ...new Set(Object.values(this.info.items).map((i) => i.role_id)),
        ].sort((a, b) => a - b);
        const role = this.info.roles[roles.indexOf(item.role_id)];
        el[0].classList.add(`o_pan_role_${used.indexOf(item.role_id) % 4}`);
        el[0].classList.toggle(
            "o_pan_selected",
            this.pan.selected.includes(item.id)
        );
        el[0].title = role ? `${item.name}: ${role.name}` : item.name;
        const label = el[0].querySelector(".o_sign_placeholder");
        label.textContent = item.placeholder || item.name;
        label.style.textAlign = item.pan_align || "left";
        el[0].classList.toggle("o_pan_read_only", Boolean(item.pan_read_only));
        el[0].classList.toggle(
            "o_pan_small",
            ["check", "pan_radio"].includes(item.field_type)
        );
        return el;
    },
});
