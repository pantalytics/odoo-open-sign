import base64
import json
from io import BytesIO

from PIL import Image

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import mute_logger
from odoo.tools.pdf import PdfReader

from .common import signature_png
from .test_rights import RightsCase


@tagged("post_install", "-at_install")
class TestEvidence(RightsCase, TransactionCase):
    """What a signature leaves behind is what the signer gave, and it stays."""

    def values(self, signature=None, text="Sam"):
        values = {"signature": signature or signature_png(), "text": text}
        return {
            key: dict(item, value=values.get(item["field_type"]))
            for key, item in self.request.signatory_data.items()
        }

    def drawn(self):
        page = PdfReader(BytesIO(base64.b64decode(self.request.data))).pages[-1]
        images = [
            x.get_object()
            for x in self.xobjects(page)
            if x.get_object()["/Subtype"] == "/Image"
        ]
        return images

    def xobjects(self, page):
        return list(page["/Resources"].get("/XObject", {}).values())

    def test_the_image_that_was_checked_is_the_one_drawn(self):
        good = signature_png().partition(",")[2]
        junk = base64.b64encode(b"no image at all").decode()
        self.signer.action_sign(
            self.values(signature=f"data:image/png;base64,{junk},{good}")
        )
        kept = next(
            i["value"]
            for i in self.request.signatory_data.values()
            if i["field_type"] == "signature" and i["role_id"] == self.signer.role_id.id
        )
        self.assertNotIn(junk, kept)
        head, _comma, data = kept.partition(",")
        self.assertEqual(head, "data:image/png;base64")
        self.assertEqual(Image.open(BytesIO(base64.b64decode(data))).size, (60, 20))
        self.assertTrue(self.drawn())

    def test_an_empty_signature_does_not_sign(self):
        for color in ("white", "black"):
            with self.subTest(color=color), self.assertRaises(UserError):
                self.signer.action_sign(
                    self.values(signature=signature_png(ink=color, color=color))
                )
        clear = BytesIO()
        Image.new("RGBA", (60, 20), (0, 0, 0, 0)).save(clear, format="PNG")
        value = "data:image/png;base64," + base64.b64encode(clear.getvalue()).decode()
        with self.assertRaises(UserError):
            self.signer.action_sign(self.values(signature=value))

    def test_a_value_that_is_not_drawn_does_not_sign(self):
        self.patch(
            type(self.signer), "_get_pdf_page_signature", lambda self, item, box: False
        )
        with self.assertRaises(UserError):
            self.signer.action_sign(self.values())

    def test_text_stays_in_its_field(self):
        before = self.page_text()
        for text in ("word " * 150, "W" * 400):
            with self.subTest(text=text[:10]), self.assertRaises(UserError):
                self.signer.action_sign(self.values(text=text))
        name = "Sam van der Lange-Achternaam tot Hier en Verder & Zonen Holding"
        self.signer.action_sign(self.values(text=name))
        self.assertIn(name[:20], self.page_text())
        self.assertNotIn(name[:20], before)
        style = self.signer._getParagraphStyle()
        self.assertEqual(style.fontSize, 10)

    def page_text(self):
        reader = PdfReader(BytesIO(base64.b64decode(self.request.data)))
        return " ".join(reader.pages[-1].extract_text().split())

    def test_a_field_too_small_to_fill_in_is_not_sent(self):
        draft = self.request.copy({"signatory_data": self.request.signatory_data})
        items = json.loads(json.dumps(draft.signatory_data))
        for item in items.values():
            if item["field_type"] == "text":
                item["height"] = 0.1
        draft.signatory_data = items
        with self.assertRaises(ValidationError):
            draft.action_send()

    def test_a_request_that_was_sent_is_never_deleted(self):
        self.request.with_user(self.boss).cancel()
        with self.assertRaises(UserError):
            self.request.with_user(self.admin).unlink()
        self.assertTrue(self.request.exists())
        self.request.copy().with_user(self.admin).unlink()
        draft = self.request.copy()
        draft.cancel()
        draft.with_user(self.admin).unlink()

    def test_files_that_came_along_stay(self):
        came = self.request.copy({"user_id": self.ann.id})
        files = self.env["ir.attachment"].create(
            [
                {
                    "name": name,
                    "raw": self.pdf,
                    "res_model": "sign.oca.request",
                    "res_id": came.id,
                }
                for name in ("signed.pdf", "certificate.pdf")
            ]
        )
        came.write(
            {
                "state": "2_signed",
                "pan_imported": True,
                "pan_signed_attachment_id": files[0].id,
            }
        )
        for file in files.with_user(self.ann):
            self.assertTrue(file.raw)
            with self.assertRaises(UserError):
                file.write({"raw": b"%PDF- other"})
            with self.assertRaises(UserError):
                file.write({"res_id": self.request.id})
            with self.assertRaises(UserError):
                file.unlink()
        came.with_user(self.ann).message_post(
            body="a note", attachments=[("n.txt", b"n")]
        )

    def test_changing_the_last_day_is_in_the_log(self):
        self.request.with_user(self.ann).pan_valid_until = "2099-01-01"
        event = self.env["sign.oca.request.log"].search(
            [("request_id", "=", self.request.id), ("action", "=", "pan_changed")]
        )
        self.assertEqual(event.uid, self.ann)
        self.assertIn("2099-01-01", event.pan_note)

    def test_the_log_stays_when_the_module_goes(self):
        event = self.request._set_action_log("pan_completed")
        field = self.env["ir.model.fields"]._get("sign.oca.request.log", "action")
        field.selection_ids.filtered(
            lambda s: s.value == "pan_completed"
        )._process_ondelete()
        self.assertTrue(event.exists())

    def test_a_document_that_is_not_sent_yet_is_for_its_maker(self):
        def make(model, values):
            return self.env[model].with_user(self.ann).create(values)

        wizard = make(
            "pan.sign.send",
            {
                "name": "Private",
                "upload": base64.b64encode(self.pdf),
                "signer_ids": [(0, 0, {"partner_id": self.signer_a.id})],
            },
        )
        template = self.env["sign.oca.template"].create(
            {"name": "T", "data": base64.b64encode(self.pdf)}
        )
        generate = make(
            "sign.oca.template.generate",
            {
                "template_id": template.id,
                "signer_ids": [
                    (
                        0,
                        0,
                        {
                            "partner_id": self.signer_a.id,
                            "role_id": self.signer.role_id.id,
                        },
                    )
                ],
            },
        )
        multi = make("sign.oca.template.generate.multi", {"template_id": template.id})
        for record in (
            wizard,
            wizard.signer_ids,
            generate,
            generate.signer_ids,
            multi,
        ):
            with self.subTest(model=record._name):
                record.with_user(self.ann).read()
                for user in (self.bob, self.boss, self.admin):
                    other = record.with_user(user)
                    self.assertFalse(other.search([("id", "=", record.id)]))
                    for operation in ("read", "write", "unlink"):
                        with self.assertRaises(AccessError):
                            other.check_access(operation)

    def test_the_fields_of_a_template_are_as_open_as_the_template(self):
        template = self.env["sign.oca.template"].create(
            {
                "name": "Only Ann",
                "data": base64.b64encode(self.pdf),
                "pan_user_id": self.ann.id,
                "pan_user_ids": [(6, 0, self.ann.ids)],
                "item_ids": [
                    (
                        0,
                        0,
                        {
                            "field_id": self.env.ref("sign_oca.sign_field_text").id,
                            "role_id": self.signer.role_id.id,
                            "page": 1,
                            "position_x": 1,
                            "position_y": 1,
                            "width": 10,
                            "height": 5,
                        },
                    )
                ],
            }
        )
        Item = self.env["sign.oca.template.item"]
        for user, sees in ((self.ann, 1), (self.bob, 0), (self.boss, 1)):
            self.assertEqual(
                Item.with_user(user).search_count([("template_id", "=", template.id)]),
                sees,
                user.login,
            )


@tagged("post_install", "-at_install")
class TestEvidenceHttp(RightsCase, HttpCase):
    def test_the_chatter_does_not_delete_the_document(self):
        file = self.data_file()
        self.env.flush_all()
        for login in ("rights_ann", "rights_admin"):
            self.authenticate(login, login)
            with self.subTest(login=login), mute_logger("odoo.http"):
                self.url_open(
                    "/mail/attachment/delete",
                    data=json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "method": "call",
                            "params": {"attachment_id": file.id},
                        }
                    ),
                    headers={"Content-Type": "application/json"},
                )
                self.env.invalidate_all()
                self.assertTrue(file.exists())
                self.assertTrue(self.request.data)
