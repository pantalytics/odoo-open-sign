import {Component} from "@odoo/owl";
import {_t} from "@web/core/l10n/translation";
import {registry} from "@web/core/registry";
import {standardFieldProps} from "@web/views/fields/standard_field_props";

const ICONS = {
    draft: "fa-pencil text-muted",
    later: "fa-hourglass-o text-muted",
    waiting: "fa-clock-o text-info",
    problem: "fa-exclamation-triangle text-danger",
    signed: "fa-check text-success",
    refused: "fa-times text-danger",
    cancelled: "fa-ban text-muted",
};

/** Each signer of a request with how far they are. */
export class SignersField extends Component {
    static template = "pan_sign.SignersField";
    static props = {...standardFieldProps};

    get signers() {
        const field = this.props.record.data[this.props.name];
        return field.records.map((record) => {
            const {partner_id: partner, pan_status: status} = record.data;
            const labels = Object.fromEntries(record.fields.pan_status.selection || []);
            return {
                id: record.id,
                name: (partner && partner.display_name) || "",
                icon: ICONS[status] || ICONS.draft,
                label: labels[status] || "",
            };
        });
    }
}

registry.category("fields").add("pan_sign_signers", {
    component: SignersField,
    displayName: _t("Signers"),
    supportedTypes: ["one2many"],
    relatedFields: [
        {name: "partner_id", type: "many2one"},
        {name: "pan_status", type: "selection"},
    ],
});
