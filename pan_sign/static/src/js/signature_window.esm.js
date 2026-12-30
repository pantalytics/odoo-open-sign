/** @odoo-module **/
/* global document, Image */
import {Component, useEffect, useState} from "@odoo/owl";
import {Dialog} from "@web/core/dialog/dialog";
import {NameAndSignature} from "@web/core/signature/name_and_signature";
import {SignatureDialog} from "@web/core/signature/signature_dialog";
import {getDataURLFromFile} from "@web/core/utils/urls";

/** What the server keeps of a picture: more than a field on paper needs. */
const PICTURE = {width: 1200, height: 600};

/** Opens with what the signer made for an earlier document, ready to be adopted. */
class KeptSignature extends NameAndSignature {
    setup() {
        super.setup();
        useEffect(
            (el) => {
                if (el && this.props.signature.kept) {
                    this.printImage(this.props.signature.kept);
                }
            },
            () => [this.signatureRef.el]
        );
    }
}

export class SignatureWindow extends SignatureDialog {
    static components = {Dialog, NameAndSignature: KeptSignature};
    static props = {...SignatureDialog.props, kept: {type: String, optional: true}};
    setup() {
        super.setup();
        this.signature.kept = this.props.kept;
    }
}

/** The details of a company, typed, or a picture of its stamp. */
export class StampWindow extends Component {
    static template = "pan_sign.StampWindow";
    static components = {Dialog};
    static props = {
        value: {type: String, optional: true},
        close: Function,
        confirm: Function,
    };
    setup() {
        const value = this.props.value || "";
        const picture = value.startsWith("data:");
        this.state = useState({
            text: picture ? "" : value,
            image: picture ? value : false,
            invalid: false,
        });
    }
    get isEmpty() {
        return !this.state.image && !this.state.text.trim();
    }
    async onFile(ev) {
        const [file] = ev.target.files;
        if (!file) {
            return;
        }
        this.state.invalid = false;
        try {
            this.state.image = await asPicture(await getDataURLFromFile(file));
        } catch {
            this.state.invalid = true;
        }
        ev.target.value = "";
    }
    onConfirm() {
        this.props.confirm(this.state.image || this.state.text.trim());
        this.props.close();
    }
}

async function asPicture(source) {
    const image = new Image();
    image.src = source;
    await image.decode();
    const scale = Math.min(
        1,
        PICTURE.width / image.width,
        PICTURE.height / image.height
    );
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    canvas.getContext("2d").drawImage(image, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/png");
}
