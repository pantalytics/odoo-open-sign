"""Fields that Odoo fills in, with the ways to send: later, joined, in person, and with
another signer than was asked first."""

import base64
import re
from datetime import timedelta

from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from .common import SignerCase, TemplateCase, pdf_of, signature_png


class SendFieldsCase(TemplateCase):
    def linked(self, request, path, read_only=True, **vals):
        """A field with something of the contact, placed for the first signer."""
        field = self.env["sign.oca.field"].create(
            {
                "name": f"Linked {path}",
                "field_type": "text",
                "pan_link": "signer",
                "pan_path": path,
            }
        )
        vals = {"field_id": field.id, "position_y": 60, "width": 40, **vals}
        [item] = request.pan_add_items([vals])
        request.pan_update_items(
            {item["id"]: {"pan_read_only": read_only, "required": False}}
        )
        return item["id"]

    def item(self, request, name):
        [found] = [
            item for item in request._pan_asked_items().values() if item["name"] == name
        ]
        return found


@tagged("post_install", "-at_install")
class TestFieldsSending(SendFieldsCase, TransactionCase):
    def leave(self, request, meanwhile=None):
        moment = fields.Datetime.now() + timedelta(days=1)
        request._pan_schedule(moment)
        self.assertFalse(request.sudo().pan_fields_hash)
        if meanwhile:
            meanwhile()
        with freeze_time(moment + timedelta(minutes=1)):
            self.env["sign.oca.request"]._cron_pan_sign_scheduled()

    def test_a_scheduled_request_is_filled_in_when_it_leaves(self):
        self.signer_a.city = "Utrecht"
        request = self.draft()
        self.linked(request, "city")
        self.leave(request, lambda: self.signer_a.write({"city": "Gent"}))
        self.assertEqual(request.state, "0_sent")
        self.assertEqual(self.item(request, "Linked city")["pan_value"], "Gent")
        self.assertEqual(request.sudo().pan_fields_hash, request._pan_fields_digest())
        self.assertFalse(request.pan_altered)
        self.sign_all(request.signer_ids)
        self.assertEqual(request.state, "2_signed")

    def test_the_cron_reads_no_more_than_the_sender(self):
        self.signer_a.city = "Utrecht"
        request = self.draft()
        self.linked(request, "city")
        city = self.env["res.partner"]._fields["city"]
        groups = city.groups
        self.addCleanup(setattr, city, "groups", groups)

        def closed():
            city.groups = "base.group_system"

        self.leave(request, closed)
        self.assertEqual(request.state, "1_draft")
        self.assertFalse(request.sudo().pan_fields_hash)
        log = self.logs(request).filtered(lambda line: line.action == "pan_not_sent")
        self.assertIn("You may not read", log.pan_note)
        self.assertNotIn("Utrecht", str(request._pan_asked_items()))

    def test_the_fields_are_moved_before_they_are_hashed(self):
        request = self.draft()
        document = request.env["pan.sign.document"].create(
            {
                "request_id": request.id,
                "name": "Cover",
                "file": base64.b64encode(pdf_of("Cover 1", "Cover 2")),
            }
        )
        document.sequence = 0
        self.assertEqual({i["page"] for i in request.signatory_data.values()}, {3})
        request.action_send()
        self.assertEqual({i["page"] for i in request.signatory_data.values()}, {3})
        self.assertEqual(request.sudo().pan_fields_hash, request._pan_fields_digest())
        self.assertFalse(request.pan_altered)
        self.sign_all(request.signer_ids)
        self.assertEqual(request.state, "2_signed")
        self.assertFalse(request.pan_altered)

    def test_many_get_their_own_values(self):
        self.signer_a.city, self.signer_b.city = "Utrecht", "Gent"
        field = self.env["sign.oca.field"].create(
            {
                "name": "Linked city",
                "field_type": "text",
                "pan_link": "signer",
                "pan_path": "city",
            }
        )
        [item] = self.template.pan_add_items(
            [{"field_id": field.id, "role_id": self.role.id, "position_y": 60}]
        )
        self.template.pan_update_items({item["id"]: {"pan_read_only": True}})
        wizard = self.env["pan.sign.many"].with_user(self.ann)
        action = wizard.create(
            {
                "template_id": self.template.id,
                "partner_ids": [(6, 0, (self.signer_a | self.signer_b).ids)],
            }
        ).action_send()
        requests = self.env["sign.oca.request"].search(action["domain"])
        self.assertEqual(
            {
                r.signer_ids.partner_id.city: self.item(r, "Linked city")["pan_value"]
                for r in requests
            },
            {"Utrecht": "Utrecht", "Gent": "Gent"},
        )

    def test_a_colleague_does_not_read_what_was_read_for_another(self):
        """Offered or read only: they sign the same request and read its fields."""
        for read_only in (False, True):
            self.signer_a.city = "Utrecht"
            template = self.make_template(self.role, self.other_role)
            colleague = new_test_user(
                self.env, f"reads_{read_only}", "base.group_user", email="r@example.com"
            )
            request = self.draft(
                self.signer_a | colleague.partner_id, template=template
            )
            number = str(
                self.linked(request, "city", read_only=read_only, role_id=self.role.id)
            )
            request.action_send()
            for user in (colleague, self.ann):
                [kept] = request.with_user(user).read(["signatory_data"])
                self.assertIn(number, kept["signatory_data"])
                self.assertNotIn("Utrecht", str(kept))
                with self.assertRaises(AccessError):
                    request.with_user(user).read(["pan_values"])
            mine, theirs = request.signer_ids.sudo().sorted("pan_sequence")
            self.assertIn("Utrecht", str(mine.get_info()["items"]))
            self.assertNotIn("Utrecht", str(theirs.get_info()["items"]))
            # It is still part of what was sent.
            self.assertFalse(request.pan_altered)
            request.sudo().pan_values = {number: "Gent"}
            request.invalidate_recordset()
            self.assertIn("Fields", request.pan_altered)

    def test_a_sign_user_who_signs_reads_no_values_in_the_log(self):
        self.signer_a.city = "Utrecht"
        template = self.make_template(self.role, self.other_role)
        request = self.draft(self.signer_a | self.bob.partner_id, template=template)
        self.linked(request, "city", role_id=self.role.id)
        request.action_send()
        mine = [("request_id", "=", request.id)]
        notes = {
            user: str(
                self.env["sign.oca.request.log"]
                .with_user(user)
                .search(mine)
                .mapped("pan_note")
            )
            for user in (self.ann, self.bob)
        }
        self.assertIn("Utrecht", notes[self.ann])
        self.assertNotIn("Utrecht", notes[self.bob])

    # -- somebody else -----------------------------------------------------

    def test_the_hash_of_the_fields_is_for_nobody(self):
        """With it, a signer could try what was offered to another until it fits."""
        request = self.draft()
        self.linked(request, "email", read_only=False)
        request.action_send()
        self.assertTrue(request.sudo().pan_fields_hash)
        boss = new_test_user(self.env, "hash_boss", "sign_oca.sign_oca_group_manager")
        for user in (request.user_id, boss):
            theirs = request.with_user(user)
            with self.assertRaises(AccessError):
                theirs.read(["pan_fields_hash"])
            with self.assertRaises(AccessError):
                theirs.search([("pan_fields_hash", "like", "a%")])
            self.assertFalse(theirs.pan_altered)
            self.assertNotIn("pan_fields_hash", theirs.fields_get())
        data = dict(request.signatory_data)
        key = next(iter(data))
        data[key] = dict(data[key], page=2)
        request.sudo().signatory_data = data
        request.invalidate_recordset()
        self.assertEqual(request.with_user(boss).pan_altered, "Fields")

    def test_another_signer_leaves_the_fields_alone(self):
        self.signer_a.city = "Utrecht"
        request = self.draft(pan_may_replace=True)
        number = str(self.linked(request, "city", read_only=False))
        request.action_send()
        before = request._pan_asked_items()
        self.assertEqual(before[number]["pan_value"], "Utrecht")
        info = request.signer_ids.sudo().get_info()
        self.assertEqual(info["items"][number]["pan_value"], "Utrecht")
        new = request.signer_ids._pan_replace(self.signer_b.with_user(self.ann))
        self.assertEqual(request._pan_asked_items(), before)
        self.assertFalse(request.pan_altered)
        # What was offered to Ann is not for Bob.
        self.assertNotIn("Utrecht", str(new.sudo().get_info()))
        self.sign_all(new)
        self.assertEqual(request.state, "2_signed")
        self.assertFalse(request.pan_altered)

    def test_a_read_only_value_has_to_be_right_for_who_signs(self):
        self.signer_a.city, self.signer_b.city = "Utrecht", "Gent"
        request = self.draft(pan_may_replace=True)
        self.linked(request, "city")
        request.action_send()
        old, someone = request.signer_ids, self.signer_b.with_user(self.ann)
        with self.assertRaises(UserError) as caught:
            old._pan_replace(someone)
        self.assertIn("filled in for the first signer", str(caught.exception))
        self.assertEqual(request.signer_ids.partner_id, self.signer_a)
        self.signer_b.city = "Utrecht"
        new = request.signer_ids._pan_replace(self.signer_b.with_user(self.ann))
        self.sign_all(new)
        self.assertEqual(request.state, "2_signed")


@tagged("post_install", "-at_install")
class TestKeptInPerson(SignerCase, SendFieldsCase, HttpCase):
    def in_person(self, partner):
        request = self.draft(partner, pan_in_person=True)
        request.action_send()
        signer = request.signer_ids.sudo()
        self.authenticate("make_ann", "make_ann")
        page = f"/pan_sign/in_person/{request.id}"
        text = self.url_open(page).text
        token = re.search(r'name="csrf_token" value="([^"]+)"', text)[1]
        self.url_open(f"{page}/{signer.id}", data={"csrf_token": token})
        signer.invalidate_recordset()
        self.assertTrue(signer.pan_person_token)
        return signer

    def test_a_stored_signature_is_not_for_who_signs_on_the_device(self):
        kept = signature_png("blue").partition(",")[2]
        self.ann.sudo().write({"pan_sign_signature": kept, "pan_sign_initials": kept})
        colleague = new_test_user(self.env, "other_one", email="o@us.example.com")
        colleague.sudo().write({"pan_sign_signature": kept, "pan_sign_initials": kept})
        before = self.ann.sudo().pan_sign_signature
        for partner in (self.signer_a, colleague.partner_id):
            signer = self.in_person(partner)
            base = f"{signer.id}/{signer.pan_person_token}"
            info = self.rpc(f"/sign_oca/info/{base}")
            self.assertFalse(info["pan_sign"]["kept"])
            self.assertNotIn(kept[:200], str(info))
            items = info["items"]
            for item in items.values():
                item["value"] = signature_png("red")
            self.rpc(f"/sign_oca/sign/{base}", items=items)
            signer.invalidate_recordset()
            self.assertTrue(signer.signed_on)
            # And what they drew is not kept for the owner of the device.
            self.ann.invalidate_recordset()
            colleague.invalidate_recordset()
            self.assertEqual(self.ann.sudo().pan_sign_signature, before)
            self.assertEqual(colleague.sudo().pan_sign_signature, before)
