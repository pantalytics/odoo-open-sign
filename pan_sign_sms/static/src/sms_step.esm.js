/** @odoo-module **/
import {Component, useState} from "@odoo/owl";
import {Dialog} from "@web/core/dialog/dialog";
import {SignOcaPdfPortal} from "@sign_oca/components/sign_oca_pdf_portal/sign_oca_pdf_portal.esm";
import {patch} from "@web/core/utils/patch";
import {useAutofocus} from "@web/core/utils/hooks";

export class SmsStep extends Component {
    static template = "pan_sign_sms.SmsStep";
    static components = {Dialog};
    static props = {
        step: Object,
        send: Function,
        done: Function,
        close: Function,
    };
    setup() {
        this.state = useState({step: this.props.step, code: "", busy: false});
        useAutofocus();
    }
    async answer(answer) {
        if (this.state.busy) {
            return;
        }
        this.state.busy = true;
        try {
            const result = await this.props.send(answer);
            if (result && result.pan_extra) {
                this.state.step = result.pan_extra;
                this.state.code = "";
            } else {
                this.props.done(result);
                this.props.close();
            }
        } finally {
            this.state.busy = false;
        }
    }
    confirm() {
        if (this.state.code.trim()) {
            this.answer({code: this.state.code});
        }
    }
    again() {
        this.answer({again: true});
    }
}

patch(SignOcaPdfPortal.prototype, {
    async panExtraStep(step, send) {
        if (step.method !== "sms") {
            return super.panExtraStep(...arguments);
        }
        return new Promise((resolve) => {
            this.dialogService.add(
                SmsStep,
                {step, send, done: (result) => resolve(result || {})},
                {onClose: () => resolve(false)}
            );
        });
    },
});
