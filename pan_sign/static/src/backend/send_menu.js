import {Component} from "@odoo/owl";
import {DropdownItem} from "@web/core/dropdown/dropdown_item";
import {_t} from "@web/core/l10n/translation";
import {rpc} from "@web/core/network/rpc";
import {registry} from "@web/core/registry";
import {user} from "@web/core/user";
import {useService} from "@web/core/utils/hooks";

/** Have the record of any form signed, from its action menu. */
export class SendMenuItem extends Component {
    static template = "pan_sign.SendMenuItem";
    static components = {DropdownItem};
    static props = {};

    setup() {
        this.action = useService("action");
    }

    async send() {
        const record = this.env.model.root;
        // What is printed is what was saved.
        if (!(await record.save()) || !record.resId) {
            return;
        }
        await this.action.doAction(
            {
                type: "ir.actions.act_window",
                name: _t("Request Signature"),
                res_model: "pan.sign.send",
                views: [[false, "form"]],
                target: "new",
                context: {active_model: record.resModel, active_id: record.resId},
            },
            {onClose: () => record.load()}
        );
    }
}

const offered = {};

/** The server decides which models: asked once for each. */
function isOffered(model) {
    if (!(model in offered)) {
        offered[model] = rpc("/web/dataset/call_kw/pan.sign.send/pan_sign_offered", {
            model: "pan.sign.send",
            method: "pan_sign_offered",
            args: [model],
            kwargs: {},
        }).catch(() => {
            delete offered[model];
            return false;
        });
    }
    return offered[model];
}

registry.category("cogMenu").add(
    "pan-sign-send",
    {
        Component: SendMenuItem,
        groupNumber: 30,
        isDisplayed: async (env) => {
            const {viewType, actionType} = env.config;
            if (viewType !== "form" || actionType !== "ir.actions.act_window") {
                return false;
            }
            const model = env.searchModel && env.searchModel.resModel;
            return (
                Boolean(model) &&
                (await user.hasGroup("sign_oca.sign_oca_group_user")) &&
                isOffered(model)
            );
        },
    },
    {sequence: 30}
);
