import base64
from io import BytesIO

from PIL import Image

from odoo.tools import misc


def sample_pdf():
    with open(misc.file_path("pan_sign/tests/empty.pdf"), "rb") as handle:
        return handle.read()


def signature_png():
    buf = BytesIO()
    Image.new("RGB", (60, 20), "white").save(buf, format="PNG")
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
