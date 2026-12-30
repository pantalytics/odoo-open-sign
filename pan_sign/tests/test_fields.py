"""The types of fields, what is set on a document, and what the server takes from the
browser of a signer."""

import base64
from io import BytesIO
from unittest.mock import patch

from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools.pdf import PdfFileReader

from ..hooks import add_field_types, remember_fields
from ..models import sign_oca_field
from .common import PanSignCase, SignerCase, sample_pdf, signature_png

SIGN_USER = "sign_oca.sign_oca_group_user"


def words(pdf):
    pages = PdfFileReader(BytesIO(pdf)).pages
    return " ".join(" ".join(page.extractText() for page in pages).split())


class FieldCase(PanSignCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.kinds = {
            field.field_type: field
            for field in cls.env["sign.oca.field"].search([], order="id desc")
            if not field.default_value
        }
        cls.signature = cls.kinds["signature"]

    @classmethod
    def draft(cls, partners=None, **values):
        request = cls.send(partners or cls.signer_a, placement="manual", **values)
        for y, role in enumerate(request.signer_ids.role_id):
            cls.place(request, "signature", position_y=80 + y * 8, role_id=role.id)
        return request

    @classmethod
    def place(cls, request, kind, **vals):
        field = kind if not isinstance(kind, str) else cls.kinds[kind]
        given = {"field_id": field.id, "position_x": 10, "position_y": 10}
        return request.pan_add_items([{**given, **vals}])

    def values(self, request, **values):
        """What the browser of the signer sends."""
        items = {k: dict(item) for k, item in request.signatory_data.items()}
        for item in items.values():
            kind = item["field_type"]
            item["value"] = signature_png() if kind == "signature" else False
        for number, value in values.items():
            items[number.lstrip("n")]["value"] = value
        return items

    def sign_as(self, request, signer=None, **values):
        signer = signer or request.signer_ids[:1]
        with self.cr.savepoint():
            return signer.sudo().action_sign(self.values(request, **values))

    def value(self, request, item):
        return request.signatory_data[str(item["id"])]["value"]


@tagged("post_install", "-at_install")
class TestFieldTypes(FieldCase, TransactionCase):
    def test_every_type_can_be_placed(self):
        types = dict(self.env["sign.oca.field"]._fields["field_type"].selection)
        self.assertEqual(set(self.kinds), set(types))
        self.assertEqual(set(sign_oca_field.SIZES), set(types))

    def test_multiline_text(self):
        request = self.draft()
        [item] = self.place(request, "pan_textarea")
        request.action_send()
        sent = "First line \n  Second   line\r\nThird & <b>last</b>"
        self.sign_as(request, **{f"n{item['id']}": sent})
        self.assertEqual(
            self.value(request, item), "First line\nSecond line\nThird & <b>last</b>"
        )
        self.assertIn("Third & <b>last</b>", words(base64.b64decode(request.data)))

    def test_text_that_does_not_fit_is_refused(self):
        request = self.draft()
        [item] = self.place(request, "pan_textarea", height=4)
        request.action_send()
        with self.assertRaisesRegex(UserError, "does not fit"):
            self.sign_as(request, **{f"n{item['id']}": "\n".join("abcdefghijkl")})
        with self.assertRaisesRegex(UserError, "cannot be printed"):
            self.sign_as(request, **{f"n{item['id']}": "漢字"})
        self.assertEqual(request.state, "0_sent")

    def test_selection_takes_its_options_only(self):
        request = self.draft()
        [item] = self.place(request, "pan_selection", pan_options="Red\n\n Blue \nRed")
        self.assertEqual(item["pan_options"], ["Red", "Blue"])
        request.action_send()
        for wrong in ("Green", "red", ["Red"], {"a": 1}, True):
            with self.assertRaisesRegex(ValidationError, "one of the options"):
                self.sign_as(request, **{f"n{item['id']}": wrong})
        with self.assertRaisesRegex(ValidationError, "not filled in"):
            self.sign_as(request)
        self.sign_as(request, **{f"n{item['id']}": "Blue"})
        self.assertEqual(self.value(request, item), "Blue")
        self.assertIn("Blue", words(base64.b64decode(request.data)))

    def test_a_selection_without_options_is_not_sent(self):
        request = self.draft()
        [item] = self.place(request, "pan_selection")
        with self.assertRaisesRegex(ValidationError, "at least one option"):
            request.action_send()
        request.set_item_data(item["id"], {"pan_options": "Word " * 60})
        with self.assertRaisesRegex(ValidationError, "too small"):
            request.action_send()

    def test_radio_is_one_of_its_buttons(self):
        request = self.draft()
        one, two = self.place(request, "pan_radio")
        self.assertEqual(one["pan_group"], two["pan_group"])
        [three] = request.pan_add_option(one["id"])
        self.assertEqual(three["pan_group"], one["pan_group"])
        self.assertGreater(three["position_y"], two["position_y"])
        request.action_send()
        with self.assertRaisesRegex(ValidationError, "not filled in"):
            self.sign_as(request)
        with self.assertRaisesRegex(ValidationError, "Choose one option"):
            self.sign_as(request, **{f"n{one['id']}": True, f"n{two['id']}": True})
        self.sign_as(request, **{f"n{two['id']}": True})
        found = [self.value(request, i) for i in (one, two, three)]
        self.assertEqual(found, [False, True, False])

    def test_an_optional_choice_may_stay_open(self):
        request = self.draft()
        one, _two = self.place(request, "pan_radio", required=False)
        request.action_send()
        self.sign_as(request)
        self.assertEqual(request.state, "2_signed")
        self.assertFalse(self.value(request, one))

    def test_a_choice_changes_and_goes_as_one(self):
        request = self.draft(self.signer_a | self.signer_b)
        roles = request.signer_ids.role_id
        one, two = self.place(request, "pan_radio", role_id=roles[0].id)
        request.pan_update_items(
            {one["id"]: {"role_id": roles[1].id, "required": False, "position_x": 40}}
        )
        other = request.signatory_data[str(two["id"])]
        self.assertEqual((other["role_id"], other["required"]), (roles[1].id, False))
        self.assertEqual(other["position_x"], 10)
        gone = request.pan_delete_items([one["id"]])
        self.assertEqual(gone, [one["id"], two["id"]])

    def test_a_copied_choice_is_a_choice_of_its_own(self):
        request = self.draft()
        one, two = self.place(request, "pan_radio")
        copies = request.pan_add_items([one, two])
        groups = {item["pan_group"] for item in copies}
        self.assertEqual(len(groups), 1)
        self.assertNotIn(one["pan_group"], groups)

    def test_a_choice_that_was_broken_is_not_sent(self):
        request = self.draft(self.signer_a | self.signer_b)
        _one, two = self.place(request, "pan_radio")
        data = request.signatory_data
        data[str(two["id"])]["role_id"] = request.signer_ids.role_id[1].id
        request.signatory_data = data
        with self.assertRaisesRegex(ValidationError, "at least two options"):
            request.action_send()

    def test_initials_on_every_page(self):
        request = self.draft()
        pages = len(PdfFileReader(BytesIO(sample_pdf())).pages)
        items = request.pan_add_items(
            [{"field_id": self.kinds["pan_initial"].id}], every_page=True
        )
        self.assertEqual([i["page"] for i in items], list(range(1, pages + 1)))
        request.action_send()
        with self.assertRaisesRegex(ValidationError, "not filled in"):
            self.sign_as(request)
        self.sign_as(request, **{f"n{i['id']}": signature_png() for i in items})
        self.assertEqual(request.state, "2_signed")

    def test_strikethrough_is_up_to_the_signer(self):
        request = self.draft()
        [one] = self.place(request, "pan_strikethrough", required=True, height=10)
        [two] = self.place(request, "pan_strikethrough", position_y=40)
        self.assertFalse(one["required"])
        request.action_send()
        self.assertGreater(request.signatory_data[str(one["id"])]["pan_lines"], 1)
        self.sign_as(request, **{f"n{one['id']}": "anything"})
        self.assertIs(self.value(request, one), True)
        self.assertIs(self.value(request, two), False)

    def test_stamp_typed_or_a_picture(self):
        company = self.env["res.partner"].create(
            {"name": "Stamp Works", "is_company": True, "street": "Main Street 1"}
        )
        self.signer_a.parent_id = company
        for value in ("Stamp Works\nMain Street 1", signature_png()):
            request = self.draft()
            [item] = self.place(request, "pan_stamp")
            request.action_send()
            offered = request._pan_asked_items()[str(item["id"])]["pan_value"]
            self.assertIn("Stamp Works", offered)
            self.assertIn("Main Street 1", offered)
            with self.assertRaisesRegex(ValidationError, "not filled in"):
                self.sign_as(request)
            self.sign_as(request, **{f"n{item['id']}": value})
            kept = self.value(request, item)
            self.assertEqual(kept[:5], value[:5])
        with self.assertRaisesRegex(UserError, "cannot be read"):
            request.signer_ids._pan_clean_value(item, "data:image/svg+xml,<svg/>")

    def test_the_place_is_on_the_page(self):
        request = self.draft()
        for wrong in (
            {"position_x": -5},
            {"position_y": 101},
            {"width": "wide"},
            {"page": 99},
            {"pan_align": "top"},
        ):
            with self.assertRaises(ValidationError):
                self.place(request, "text", **wrong)

    def test_only_what_a_place_has_is_taken(self):
        """The type, the value and where it is read from are not for the caller."""
        request = self.draft()
        [item] = self.place(
            request, "text", field_type="check", value="x", pan_path="vat", id=99
        )
        request.set_item_data(
            item["id"], {"field_type": "signature", "pan_value": "y", "name": "z"}
        )
        kept = request.signatory_data[str(item["id"])]
        self.assertEqual(kept["field_type"], "text")
        self.assertFalse(kept["value"] or kept["pan_path"] or kept.get("pan_value"))
        self.assertEqual(kept["name"], self.kinds["text"].name)

    def test_another_type_brings_all_of_its_own(self):
        request = self.draft()
        [item] = self.place(request, "text")
        date = self.env.ref("pan_sign.sign_field_date")
        request.set_item_data(item["id"], {"field_id": date.id})
        kept = request.signatory_data[str(item["id"])]
        self.assertEqual((kept["name"], kept["default_value"]), (date.name, "pan_date"))

    def test_a_sent_request_keeps_its_fields(self):
        request = self.draft()
        [item] = self.place(request, "text")
        request.action_send()
        for change in (
            lambda: self.place(request, "text"),
            lambda: request.pan_update_items({item["id"]: {"placeholder": "x"}}),
            lambda: request.pan_delete_items([item["id"]]),
        ):
            with self.assertRaises(UserError):
                change()

    def test_changed_behind_our_back(self):
        """In the database: nobody signs it, and the request says so."""
        request = self.draft()
        [item] = self.place(request, "pan_selection", pan_options="Yes\nNo")
        request.action_send()
        self.assertFalse(request.pan_altered)
        data = request.signatory_data
        data[str(item["id"])]["pan_options"] = ["Yes", "Maybe"]
        request.sudo().signatory_data = data
        self.assertIn("Fields", request.pan_altered)
        self.assertFalse(request.signer_ids._pan_is_open())
        with self.assertRaisesRegex(UserError, "fields of this document were changed"):
            self.sign_as(request, **{f"n{item['id']}": "Maybe"})

    def test_signing_does_not_change_the_fields(self):
        request = self.draft(self.signer_a | self.signer_b)
        roles = request.signer_ids.sorted("id").role_id
        [item] = self.place(request, "pan_textarea", role_id=roles[0].id)
        request.action_send()
        kept = request.pan_fields_hash
        first = request.signer_ids.filtered(lambda s: s.role_id == roles[0])
        self.sign_as(request, first, **{f"n{item['id']}": "Text"})
        self.assertEqual(request._pan_fields_digest(), kept)
        self.sign_as(request, request.signer_ids - first)
        self.assertEqual(request.state, "2_signed")
        self.assertFalse(request.pan_altered)

    def test_the_answers_are_in_the_hash_of_the_signature(self):
        request = self.draft()
        one, two = self.place(request, "pan_radio")
        request.action_send()
        self.sign_as(request, **{f"n{one['id']}": True})
        self.assertFalse(request.signer_ids.altered_hash)
        data = request.signatory_data
        data[str(one["id"])]["value"] = False
        data[str(two["id"])]["value"] = True
        request.sudo().signatory_data = data
        request.signer_ids.invalidate_recordset()
        self.assertTrue(request.signer_ids.altered_hash)


@tagged("post_install", "-at_install")
class TestFieldsOfATemplate(FieldCase, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.template = cls.env["sign.oca.template"].create(
            {"name": "Lease", "data": base64.b64encode(cls.pdf)}
        )
        cls.role = cls.env.ref("pan_sign.sign_role_signer_1")

    def test_a_request_gets_them_as_they_were_placed(self):
        vals = {"role_id": self.role.id, "pan_align": "right"}
        self.place(self.template, "signature", role_id=self.role.id)
        [choice] = self.place(
            self.template, "pan_selection", pan_options="A\nB", position_y=20, **vals
        )
        self.place(self.template, "pan_radio", position_y=30, role_id=self.role.id)
        self.assertEqual(choice["pan_options"], ["A", "B"])
        info = self.template.get_info()
        self.assertEqual(len(info["items"]), 4)
        wizard = self.env["sign.oca.template.generate"].create(
            {
                "template_id": self.template.id,
                "signer_ids": [
                    (0, 0, {"role_id": self.role.id, "partner_id": self.signer_a.id})
                ],
            }
        )
        request = self.env["sign.oca.request"].browse(wizard.generate()["res_id"])
        self.assertEqual(request.state, "0_sent")
        items = {i["field_type"]: i for i in request.signatory_data.values()}
        self.assertEqual(items["pan_selection"]["pan_options"], ["A", "B"])
        self.assertEqual(items["pan_selection"]["pan_align"], "right")
        self.assertTrue(items["pan_radio"]["pan_group"])
        self.template.pan_update_items({choice["id"]: {"pan_options": "C"}})
        items = {i["field_type"]: i for i in request.signatory_data.values()}
        self.assertEqual(items["pan_selection"]["pan_options"], ["A", "B"])

    def test_the_editor_asks_the_rights_of_the_template(self):
        ann = new_test_user(self.env, "fields_ann", SIGN_USER)
        bob = new_test_user(self.env, "fields_bob", SIGN_USER)
        self.template.pan_user_id = ann
        [item] = self.place(self.template.with_user(ann), "text", role_id=self.role.id)
        for method, given in (
            ("pan_add_items", [{"field_id": self.kinds["text"].id}]),
            ("pan_update_items", {item["id"]: {"page": 1}}),
            ("pan_delete_items", [item["id"]]),
        ):
            with self.assertRaises(AccessError):
                getattr(self.template.with_user(bob), method)(given)


@tagged("post_install", "-at_install")
class TestFillIn(FieldCase, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ann = new_test_user(
            cls.env, "fill_ann", f"{SIGN_USER},base.group_partner_manager"
        )
        cls.signer_a.write({"city": "Utrecht", "comment": "<p>Secret</p>"})
        cls.record.write({"ref": "C-2026-7", "city": "Zwolle"})
        cls.partner_model = cls.env["ir.model"]._get("res.partner")

    @classmethod
    def linked(cls, path, link="signer", **vals):
        return cls.env["sign.oca.field"].create(
            {
                "name": f"Linked {path}",
                "field_type": "text",
                "pan_link": link,
                "pan_path": path,
                "pan_model_id": cls.partner_model.id if link == "record" else False,
                **vals,
            }
        )

    def sent(self, field, **vals):
        request = self.draft()
        [item] = self.place(request, field, **vals)
        request.action_send()
        return request, item

    def test_a_path_is_names_of_fields_and_nothing_else(self):
        for wrong in (
            "name.upper()",
            "__class__",
            "env.user",
            "parent_id..name",
            "nothing",
            "child_ids.name",
            "comment",
            "image_1920",
            "parent_id.",
            "user_ids.password",
            " name",
        ):
            with self.assertRaises(ValidationError, msg=wrong), self.cr.savepoint():
                self.linked(wrong)
        with self.assertRaises(ValidationError):
            self.linked("name", field_type="signature")
        self.assertTrue(self.linked("parent_id.country_id.name"))

    def test_read_only_is_what_was_sent(self):
        request, item = self.sent(self.linked("city"), pan_read_only=True)
        self.assertEqual(
            request._pan_asked_items()[str(item["id"])]["pan_value"], "Utrecht"
        )
        log = self.env["sign.oca.request.log"].search([("request_id", "=", request.id)])
        notes = log.filtered(lambda line: line.action == "pan_saved").mapped("pan_note")
        self.assertEqual(notes, ["Ann Signer: Linked city: Utrecht"])
        self.signer_a.city = "Breda"
        self.sign_as(request, **{f"n{item['id']}": "Amsterdam"})
        self.assertEqual(self.value(request, item), "Utrecht")
        self.assertIn("Utrecht", words(base64.b64decode(request.data)))
        self.assertIn("Utrecht", words(request._pan_audit_trail_pdf()))

    def test_an_offer_is_what_the_signer_makes_of_it(self):
        request, item = self.sent(self.linked("city"))
        info = request.signer_ids.sudo().get_info()
        offered = info["items"][str(item["id"])]
        self.assertEqual(offered["pan_value"], "Utrecht")
        self.assertNotIn("pan_path", offered)
        self.sign_as(request, **{f"n{item['id']}": "Amsterdam"})
        self.assertEqual(self.value(request, item), "Amsterdam")

    def test_from_the_record(self):
        request, item = self.sent(self.linked("ref", "record"), pan_read_only=True)
        self.assertEqual(
            request._pan_asked_items()[str(item["id"])]["pan_value"], "C-2026-7"
        )
        users = self.env["ir.model"]._get("res.users")
        other = self.linked("login", "record", pan_model_id=users.id)
        shown = {field["id"] for field in request.get_info()["fields"]}
        self.assertNotIn(other.id, shown)
        with self.assertRaisesRegex(UserError, "cannot be filled in from this record"):
            self.sent(other, pan_read_only=True)
        request, item = self.sent(other)
        self.assertFalse(request._pan_asked_items()[str(item["id"])]["pan_value"])

    def test_each_with_their_own_group(self):
        """Sign administrators without rights on models make them, users of Sign use them."""
        admin = new_test_user(self.env, "fill_admin", "sign_oca.sign_oca_group_admin")
        with Form(self.env["sign.oca.field"].with_user(admin)) as form:
            form.name = "Reference"
            form.field_type = "text"
            form.pan_link = "record"
            form.pan_model_id = self.partner_model.with_user(admin)
            form.pan_path = "ref"
        found = self.env["ir.model"].with_user(admin).name_search("Contact")
        self.assertIn(self.partner_model.id, [found_id for found_id, _name in found])
        request = self.draft()
        request.user_id = self.ann
        request.message_subscribe(self.ann.partner_id.ids)
        request = request.with_user(self.ann)
        shown = {field["id"] for field in request.get_info()["fields"]}
        self.assertIn(form.record.id, shown)
        [item] = request.pan_add_items([{"field_id": form.record.id}])
        request.action_send()
        kept = request._pan_asked_items()[str(item["id"])]
        self.assertEqual(kept["pan_value"], "C-2026-7")

    def test_read_only_without_a_value_is_not_sent(self):
        with self.assertRaisesRegex(UserError, "nothing to fill in for Ann Signer"):
            self.sent(self.linked("vat"), pan_read_only=True)
        request, item = self.sent(
            self.linked("vat"), pan_read_only=True, required=False
        )
        self.sign_as(request, **{f"n{item['id']}": "NL123"})
        self.assertFalse(self.value(request, item))
        with self.assertRaisesRegex(ValidationError, "nothing fills it in"):
            self.sent(self.kinds["text"], pan_read_only=True)
        self.signer_a.city = "Long " * 60
        with self.assertRaisesRegex(UserError, "does not fit"):
            self.sent(self.linked("city"), pan_read_only=True)
        self.signer_a.city = "東京"
        with self.assertRaisesRegex(UserError, "cannot be printed"):
            self.sent(self.linked("city"), pan_read_only=True)

    def test_a_default_can_be_read_only_too(self):
        name = self.env.ref("sign_oca.sign_field_name")
        request, item = self.sent(name, pan_read_only=True)
        self.sign_as(request, **{f"n{item['id']}": "Somebody Else"})
        self.assertEqual(self.value(request, item), "Ann Signer")

    def test_what_the_sender_may_not_read(self):
        """A field for others only, and a contact of a company the sender is not in."""
        field = self.linked("city")
        locked = self.patch_groups("res.partner", "city", "base.group_system")
        with locked:
            request = self.draft().with_user(self.ann)
            request.sudo().user_id = self.ann
            request.sudo().message_subscribe(self.ann.partner_id.ids)
            [item] = self.place(request.sudo(), field, pan_read_only=True)
            with self.assertRaisesRegex(UserError, "may not read"):
                request.action_send()
            request.sudo().set_item_data(item["id"], {"pan_read_only": False})
            request.action_send()
        kept = request._pan_asked_items()[str(item["id"])]
        self.assertFalse(kept["pan_value"])

    def test_a_record_the_sender_may_not_read(self):
        other = self.env["res.company"].create({"name": "Elsewhere"})
        boss = self.env["res.partner"].create(
            {"name": "Hidden Boss", "company_id": other.id}
        )
        field = self.linked("parent_id.name")
        request = self.draft()
        [item] = self.place(request, field, pan_read_only=True)
        self.env.cr.execute(
            "UPDATE res_partner SET parent_id = %s WHERE id = %s",
            (boss.id, self.signer_a.id),
        )
        self.env.invalidate_all()
        request.user_id = self.ann
        request.message_subscribe(self.ann.partner_id.ids)
        with self.assertRaisesRegex(UserError, "may not read"):
            request.with_user(self.ann).action_send()
        # Through code with all rights, on a request of somebody who may read more.
        request.user_id = self.env.ref("base.user_admin")
        with self.assertRaisesRegex(UserError, "may not read"):
            request.with_user(self.ann).sudo().action_send()
        request.user_id = self.ann
        # Odoo itself sends, for this person: with their rights, not with its own.
        with self.assertRaisesRegex(UserError, "may not read"):
            request.sudo().with_user(1).action_send()

    def patch_groups(self, model, name, groups):
        return patch.object(self.env[model]._fields[name], "groups", groups)

    def test_in_the_words_of_the_signer(self):
        self.env["res.lang"]._activate_lang("nl_NL")
        self.signer_a.write({"lang": "nl_NL", "country_id": self.env.ref("base.nl").id})
        self.env.ref("base.nl").with_context(lang="nl_NL").name = "Nederland"
        request, item = self.sent(self.linked("country_id"), pan_read_only=True)
        kept = request._pan_asked_items()[str(item["id"])]
        self.assertEqual(kept["pan_value"], "Nederland")

    def test_one_signer_does_not_get_what_is_for_another(self):
        request = self.draft(self.signer_a | self.signer_b)
        role = request.signer_ids.filtered(
            lambda s: s.partner_id == self.signer_a
        ).role_id
        [item] = self.place(request, self.linked("city"), role_id=role.id)
        request.action_send()
        for signer in request.signer_ids.sudo():
            info = signer.get_info()["items"][str(item["id"])]
            self.assertEqual("pan_value" in info, signer.partner_id == self.signer_a)


@tagged("post_install", "-at_install")
class TestKeptSignature(FieldCase, SignerCase, HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.colleague = new_test_user(cls.env, "keeps", "base.group_user")
        cls.colleague.partner_id.email = "keeps@example.com"

    def info(self, request):
        signer = request.signer_ids
        return self.rpc(f"/sign_oca/info/{signer.id}/{signer.access_token}")

    def test_for_a_colleague_who_is_logged_in(self):
        partner = self.colleague.partner_id
        self.sign(self.send(partner).signer_ids)
        self.assertFalse(
            self.colleague.sudo().pan_sign_signature, "the link is not enough"
        )
        self.authenticate("keeps", "keeps")
        self.sign(self.send(partner).signer_ids)
        self.assertTrue(self.colleague.sudo().pan_sign_signature)
        request = self.send(partner)
        self.assertIn("signature", self.info(request)["pan_sign"]["kept"])
        self.assertFalse(self.info(self.send(self.signer_a))["pan_sign"]["kept"])
        self.authenticate(None, None)
        self.assertFalse(self.info(request)["pan_sign"]["kept"])

    def test_not_for_a_customer(self):
        new_test_user(
            self.env, "outside", "base.group_portal", partner_id=self.signer_a.id
        )
        self.authenticate("outside", "outside")
        self.sign(self.send(self.signer_a).signer_ids)
        self.assertFalse(self.signer_a.user_ids.sudo().pan_sign_signature)

    def test_nobody_reads_it(self):
        self.colleague.sudo().pan_sign_signature = signature_png().partition(",")[2]
        for user in (self.colleague, self.env.ref("base.user_admin")):
            own = self.colleague.with_user(user)
            with self.assertRaises(AccessError):
                own.read(["pan_sign_signature"])
            with self.assertRaises(AccessError):
                own.write({"pan_sign_signature": False})
        kept = (
            self.env["ir.attachment"]
            .sudo()
            .search(
                [
                    ("res_model", "=", "res.users"),
                    ("res_field", "=", "pan_sign_signature"),
                    ("res_id", "=", self.colleague.id),
                ]
            )
        )
        self.assertTrue(kept)
        with self.assertRaises(AccessError):
            kept.with_user(self.colleague).read(["datas"])


@tagged("post_install", "-at_install")
class TestFieldsOfBefore(FieldCase, TransactionCase):
    NEW = (
        "pan_align",
        "pan_group",
        "pan_link",
        "pan_model",
        "pan_options",
        "pan_path",
        "pan_read_only",
        "pan_tip",
        "pan_value",
    )

    def test_a_request_that_was_out_already(self):
        """Without any of the new keys, and with nothing changed in it."""
        request = self.send(self.signer_a | self.signer_b)
        data = {
            key: {k: v for k, v in item.items() if k not in self.NEW}
            for key, item in request.signatory_data.items()
        }
        request.sudo().write({"signatory_data": data, "pan_fields_hash": False})
        self.assertIn("Fields", request.pan_altered)
        remember_fields(self.env)
        self.assertEqual(request.signatory_data, data)
        self.assertFalse(request.pan_altered)
        for signer in request.signer_ids.sudo():
            signer.get_info()
            items = self.values(request)
            for item in items.values():
                item["value"] = item["value"] or "Typed"
            signer.action_sign(items)
        self.assertEqual(request.state, "2_signed")
        self.assertFalse(request.pan_altered)

    def test_the_new_types_come_once(self):
        stamp = self.env.ref("pan_sign.sign_field_stamp")
        self.env.ref("pan_sign.sign_field_radio").unlink()
        count = self.env["sign.oca.field"].search_count([])
        add_field_types(self.env)
        self.assertEqual(self.env["sign.oca.field"].search_count([]), count + 1)
        self.assertEqual(self.env.ref("pan_sign.sign_field_stamp"), stamp)
        self.assertEqual(
            self.env.ref("pan_sign.sign_field_radio").field_type, "pan_radio"
        )
        add_field_types(self.env)
        self.assertEqual(self.env["sign.oca.field"].search_count([]), count + 1)
