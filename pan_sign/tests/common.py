import base64
import json
from io import BytesIO

from PIL import Image, ImageDraw

from odoo.tools import misc


def sample_pdf():
    with open(misc.file_path("pan_sign/tests/empty.pdf"), "rb") as handle:
        return handle.read()


def signature_png(ink="black", color="white"):
    buf = BytesIO()
    image = Image.new("RGB", (60, 20), color)
    ImageDraw.Draw(image).line((5, 15, 55, 5), fill=ink, width=2)
    image.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


class PanSignCase:
    """A contact with a PDF on it, sent for signature to one or two people."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, mail_notrack=False))
        cls.env.user.email = "sender@example.com"
        cls.record = cls.env["res.partner"].create(
            {"name": "Acme Contract", "email": "acme@example.com"}
        )
        cls.pdf = sample_pdf()
        cls.pdf_attachment = cls.env["ir.attachment"].create(
            {
                "name": "contract.pdf",
                "raw": cls.pdf,
                "mimetype": "application/pdf",
                "res_model": "res.partner",
                "res_id": cls.record.id,
            }
        )
        cls.signer_a = cls.env["res.partner"].create(
            {"name": "Ann Signer", "email": "ann@example.com"}
        )
        cls.signer_b = cls.env["res.partner"].create(
            {"name": "Bob Signer", "email": "bob@example.com"}
        )

    @classmethod
    def send(cls, partners, **values):
        wizard = (
            cls.env["pan.sign.send"]
            .with_context(active_model=cls.record._name, active_id=cls.record.id)
            .create(
                dict(
                    {
                        "source": "attachment",
                        "attachment_id": cls.pdf_attachment.id,
                        "signer_ids": [
                            (0, 0, {"partner_id": p.id, "sequence": i})
                            for i, p in enumerate(partners)
                        ],
                        "message": "<p>Please sign before Friday.</p>",
                    },
                    **values,
                )
            )
        )
        wizard.action_send()
        return cls.env["sign.oca.request"].search(
            [("record_ref", "=", f"res.partner,{cls.record.id}")],
            order="id desc",
            limit=1,
        )


class SignerCase(PanSignCase):
    """What the browser of a signer does, over HTTP."""

    def rpc(self, url, **params):
        response = self.url_open(
            url,
            data=json.dumps({"jsonrpc": "2.0", "method": "call", "params": params}),
            headers={
                "Content-Type": "application/json",
                "User-Agent": "PanSignTest/1.0",
            },
        )
        response.raise_for_status()
        payload = response.json()
        self.assertNotIn("error", payload, payload.get("error"))
        return payload["result"]

    def sign(self, signer, overrides=None):
        """Do what the signer's browser does: read the fields, fill them, send them."""
        base = f"{signer.id}/{signer.access_token}"
        info = self.rpc(f"/sign_oca/info/{base}")
        items = {}
        for key, item in info["items"].items():
            item = dict(item)
            if item["role_id"] == info["role_id"]:
                kind = item["field_type"]
                item["value"] = (
                    signature_png() if kind == "signature" else "typed by the browser"
                )
                item.update((overrides or {}).get(kind, {}))
            items[key] = item
        self.rpc(f"/sign_oca/sign/{base}", items=items)
        return info
