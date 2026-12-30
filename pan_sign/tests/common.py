import base64
import json
from io import BytesIO

from PIL import Image, ImageDraw
from reportlab.pdfgen import canvas

from odoo.tests import new_test_user
from odoo.tools import misc
from odoo.tools.pdf import PdfReader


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
        # No test reaches the service of Odoo, whatever it forgets to mock.
        cls.env["ir.config_parameter"].set_param("sms.endpoint", "http://localhost:9")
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


def pdf_of(*texts):
    """A PDF with a page for each of these words."""
    buf = BytesIO()
    page = canvas.Canvas(buf)
    for text in texts:
        page.drawString(72, 700, text)
        page.showPage()
    page.save()
    return buf.getvalue()


def words(pdf):
    """What is on each page of a PDF."""
    return [page.extract_text().strip() for page in PdfReader(BytesIO(pdf)).pages]


class TemplateCase(PanSignCase):
    """A template that Ann made, with a signature for each of two roles on page 1."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        group = "sign_oca.sign_oca_group_user"
        cls.ann = new_test_user(cls.env, "make_ann", group, email="a@us.example.com")
        cls.bob = new_test_user(cls.env, "make_bob", group, email="b@us.example.com")
        cls.role = cls.env.ref("pan_sign.sign_role_signer_1")
        cls.other_role = cls.env.ref("pan_sign.sign_role_signer_2")
        cls.template = cls.make_template(cls.role)

    @classmethod
    def make_template(cls, *roles, pdf=None):
        signature = cls.env.ref("sign_oca.sign_field_signature")
        return (
            cls.env["sign.oca.template"]
            .with_user(cls.ann)
            .create(
                {
                    "name": "Lease",
                    "data": base64.b64encode(pdf or pdf_of("Lease")),
                    "item_ids": [
                        (
                            0,
                            0,
                            {
                                "field_id": signature.id,
                                "role_id": role.id,
                                "position_x": 10,
                                "position_y": 10 + 20 * number,
                                "width": 20,
                                "height": 5,
                            },
                        )
                        for number, role in enumerate(roles)
                    ],
                }
            )
        )

    def draft(self, partners=None, user=None, template=None, **values):
        """A request from the template, not sent yet."""
        user = user or self.ann
        template = (template or self.template).with_user(user)
        partners = partners or self.signer_a
        roles = template.item_ids.role_id
        return (
            self.env["sign.oca.request"]
            .with_user(user)
            .create(
                dict(
                    template._pan_request_vals(),
                    name="Lease",
                    template_id=template.id,
                    data=template.data,
                    signatory_data=template._get_signatory_data(),
                    signer_ids=[
                        (0, 0, {"partner_id": p.id, "role_id": r.id, "pan_sequence": n})
                        for n, (p, r) in enumerate(zip(partners, roles, strict=True), 1)
                    ],
                    **values,
                )
            )
        )

    def mails_to(self, partner):
        return self.env["mail.message"].search(
            [("partner_ids", "in", partner.ids)], order="id"
        )

    def sign_all(self, signer):
        values = {"signature": signature_png(), "text": "Typed"}
        signer.sudo().action_sign(
            {
                key: dict(item, value=values.get(item["field_type"]))
                for key, item in signer.request_id.sudo().signatory_data.items()
            }
        )

    def logs(self, request):
        return self.env["sign.oca.request.log"].search(
            [("request_id", "=", request.id), ("action", "!=", "create")], order="id"
        )

    def actions(self, request):
        return self.logs(request).mapped("action")
