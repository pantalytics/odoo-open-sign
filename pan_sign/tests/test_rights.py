import base64
import hashlib
import json

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from .common import PanSignCase, SignerCase, signature_png

USER = "sign_oca.sign_oca_group_user"
MANAGER = "sign_oca.sign_oca_group_manager"
ADMIN = "sign_oca.sign_oca_group_admin"


class RightsCase(PanSignCase):
    """Ann sends to Sam, who works here. Bob uses Sign too, Pat does not."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        company = env["res.partner"].create({"name": "Us", "is_company": True})
        cls.ann = new_test_user(env, "rights_ann", USER, email="ann@us.example.com")
        cls.bob = new_test_user(env, "rights_bob", USER, email="bob@us.example.com")
        cls.pat = new_test_user(
            env, "rights_pat", "base.group_user", email="pat@us.example.com"
        )
        cls.sam = new_test_user(
            env, "rights_sam", "base.group_user", email="sam@us.example.com"
        )
        cls.boss = new_test_user(env, "rights_boss", MANAGER)
        cls.admin = new_test_user(env, "rights_admin", ADMIN)
        # Colleagues are contacts of one company, as in many databases.
        for user in (cls.ann, cls.bob, cls.pat, cls.sam):
            user.partner_id.parent_id = company
        wizard = (
            env["pan.sign.send"]
            .with_user(cls.ann)
            .with_context(pan_sign_no_record=True)
            .create(
                {
                    "name": "Contract Sam",
                    "upload": base64.b64encode(cls.pdf),
                    "signer_ids": [
                        (0, 0, {"partner_id": cls.sam.partner_id.id, "sequence": 1}),
                        (0, 0, {"partner_id": cls.signer_a.id, "sequence": 2}),
                    ],
                }
            )
        )
        cls.request = env["sign.oca.request"].browse(wizard.action_send()["res_id"])
        cls.signer = cls.request.signer_ids.filtered(
            lambda s: s.partner_id == cls.sam.partner_id
        )

    def sign_all_fields(self, signer):
        values = {"signature": signature_png(), "text": "Sam"}
        signer.action_sign(
            {
                key: dict(item, value=values.get(item["field_type"]))
                for key, item in signer.request_id.signatory_data.items()
            }
        )

    def data_file(self, field="data"):
        return self.env["ir.attachment"].search(
            [
                ("res_model", "=", "sign.oca.request"),
                ("res_id", "=", self.request.id),
                ("res_field", "=", field),
            ]
        )


@tagged("post_install", "-at_install")
class TestRights(RightsCase, TransactionCase):
    def test_who_sees_a_request(self):
        Request = self.env["sign.oca.request"]
        Log = self.env["sign.oca.request.log"]
        for user, sees in (
            (self.ann, True),
            (self.sam, True),
            (self.boss, True),
            (self.bob, False),
            (self.pat, False),
        ):
            with self.subTest(user=user.login):
                found = Request.with_user(user).search([("id", "=", self.request.id)])
                self.assertEqual(bool(found), sees)
                self.env.invalidate_all()
                if sees:
                    names = found.signer_ids.mapped("partner_name")
                    self.assertEqual(len(names), 2)
                else:
                    with self.assertRaises(AccessError):
                        self.request.with_user(user).read(["data"])
        self.assertFalse(
            Log.with_user(self.bob).search([("request_id", "=", self.request.id)])
        )
        self.assertTrue(
            Log.with_user(self.ann).search([("request_id", "=", self.request.id)])
        )

    def test_a_rule_that_sign_oca_brings_later_opens_nothing(self):
        rule = self.env["ir.rule"].create(
            {
                "name": "Everybody reads",
                "model_id": self.env["ir.model"]._get_id("sign.oca.request"),
                "domain_force": "[(1, '=', 1)]",
                "groups": [(4, self.env.ref("base.group_user").id)],
            }
        )
        self.env["ir.model.data"].create(
            {
                "module": "sign_oca",
                "name": "a_later_rule",
                "model": "ir.rule",
                "res_id": rule.id,
            }
        )
        Request = self.env["sign.oca.request"].with_user(self.bob)
        mine = [("id", "=", self.request.id)]
        self.assertTrue(Request.search(mine))
        self.env["ir.rule"]._pan_sign_only_ours()
        self.assertFalse(Request.search(mine))

    def test_a_draft_is_not_shown_to_its_signer(self):
        draft = self.request.copy({"signer_ids": [(5, 0, 0)]})
        draft.signer_ids = [
            (
                0,
                0,
                {
                    "partner_id": self.sam.partner_id.id,
                    "role_id": self.signer.role_id.id,
                },
            )
        ]
        self.assertFalse(
            draft.with_user(self.sam).search([("id", "=", draft.id)]),
        )

    def test_nobody_reads_a_signing_link(self):
        for user in (self.ann, self.sam, self.boss, self.admin):
            with self.subTest(user=user.login):
                signer = self.signer.with_user(user)
                for name in ("access_token", "access_url"):
                    with self.assertRaises(AccessError):
                        signer.read([name])
        self.signer._set_action_log("view", access_token=self.signer.access_token)
        with self.assertRaises(AccessError):
            self.env["sign.oca.request.log"].with_user(self.admin).search_read(
                [], ["access_token"]
            )
        messages = (
            self.env["mail.message"]
            .with_user(self.ann)
            .search([("author_id", "=", self.ann.partner_id.id)])
        )
        self.assertTrue(messages)
        for signer in self.request.signer_ids:
            self.assertNotIn(signer.access_token, "".join(messages.mapped("body")))

    def test_every_request_goes_out_the_same_way(self):
        """Turning Sign Pro off on a draft does not put the link in a message."""
        draft = self.request.copy(
            {"signatory_data": self.request.signatory_data, "user_id": self.ann.id}
        )
        draft.with_user(self.ann).write({"pan_managed": False})
        draft.with_user(self.ann).action_send()
        self.assertTrue(draft.pan_managed)
        bodies = "".join(
            self.env["mail.message"].with_user(self.ann).search([]).mapped("body")
        )
        for signer in draft.signer_ids:
            self.assertTrue(signer.access_token)
            self.assertNotIn(signer.access_token, bodies)

    def test_a_sent_request_is_not_deleted(self):
        draft = self.request.copy()
        draft.with_user(self.admin).unlink()
        with self.assertRaises(UserError):
            self.request.with_user(self.admin).unlink()
        self.sign_all_fields(self.signer)
        self.request.cancel()
        with self.assertRaises(UserError):
            self.request.with_user(self.admin).unlink()

    def test_the_document_as_sent_is_kept(self):
        sent = base64.b64decode(self.request.data)
        self.sign_all_fields(self.signer)
        original = base64.b64decode(self.request.pan_original_pdf)
        self.assertEqual(original, sent)
        self.assertNotEqual(base64.b64decode(self.request.data), original)
        self.assertEqual(
            hashlib.sha256(original).hexdigest(), self.request.pan_original_hash
        )

    def test_only_the_signer_signs(self):
        self.assertEqual(
            self.signer.with_user(self.sam).sign()["url"], self.signer.access_url
        )
        for user in (self.ann, self.admin):
            with self.subTest(user=user.login), self.assertRaises(AccessError):
                self.signer.with_user(user).action_sign({})
        self.assertEqual(self.request.with_user(self.sam).signer_id, self.signer)
        self.assertTrue(self.request.with_user(self.sam).to_sign)

    def test_a_sent_request_does_not_change(self):
        request = self.request.with_user(self.ann)
        signer = self.signer.with_user(self.ann)
        other = base64.b64encode(self.pdf + b"\n")
        for values in (
            {"state": "2_signed"},
            {"data": other},
            {"signatory_data": {}},
            {"name": "Something else"},
            {"pan_signed_hash": "0"},
            {"signer_ids": [(5, 0, 0)]},
        ):
            with (
                self.subTest(values=list(values)),
                self.assertRaises(UserError),
            ):
                request.write(values)
        for values in (
            {"signed_on": "2026-01-01 10:00:00"},
            {"partner_id": self.bob.partner_id.id},
        ):
            with (
                self.subTest(values=list(values)),
                self.assertRaises(UserError),
            ):
                signer.write(values)
        with self.assertRaises(UserError):
            signer.unlink()
        for user in (self.ann, self.admin):
            attachment = self.data_file().with_user(user)
            with self.subTest(user=user.login):
                with self.assertRaises(UserError):
                    attachment.write({"raw": b"%PDF- other"})
                with self.assertRaises(UserError):
                    attachment.unlink()
                with self.assertRaises(UserError):
                    self.env["ir.attachment"].with_user(user).create(
                        {
                            "name": "data",
                            "raw": b"%PDF- other",
                            "res_model": "sign.oca.request",
                            "res_id": self.request.id,
                            "res_field": "data",
                        }
                    )
        request.pan_reminder_days = 5

    def test_only_who_sent_it_changes_it(self):
        for user in (self.bob, self.sam):
            request = self.request.with_user(user)
            self.assertFalse(request.pan_can_edit)
            for call in (
                request.cancel,
                request.action_pan_remind,
                lambda request=request: request.write({"pan_reminder_days": 1}),
            ):
                with self.subTest(user=user.login), self.assertRaises(AccessError):
                    call()
        self.assertTrue(self.request.with_user(self.boss).pan_can_edit)
        self.request.with_user(self.boss).cancel()
        self.assertEqual(self.request.state, "3_cancel")
        with self.assertRaises(UserError):
            self.request.with_user(self.boss).cancel()

    def test_a_request_starts_as_a_draft(self):
        Request = self.env["sign.oca.request"].with_user(self.ann)
        values = {"name": "Forged", "data": base64.b64encode(self.pdf)}
        with self.assertRaises(AccessError):
            Request.create(dict(values, state="2_signed"))
        forged = Request.with_context(default_state="2_signed").create(values)
        self.assertEqual(forged.state, "1_draft")
        signed = {
            "partner_id": self.sam.partner_id.id,
            "role_id": self.signer.role_id.id,
            "signed_on": "2026-01-01 10:00:00",
        }
        with self.assertRaises(AccessError):
            Request.create(dict(values, signer_ids=[(0, 0, signed)]))
        self.assertEqual(Request.create(values).state, "1_draft")

    def test_the_log_does_not_change(self):
        log = self.env["sign.oca.request.log"].with_user(self.admin)
        event = log.search([("request_id", "=", self.request.id)], limit=1)
        with self.assertRaises(AccessError):
            event.write({"ip": "192.0.2.1"})
        with self.assertRaises(AccessError):
            event.unlink()
        with self.assertRaises(AccessError):
            log.create({"request_id": self.request.id, "action": "sign"})


@tagged("post_install", "-at_install")
class TestLink(RightsCase, SignerCase, HttpCase):
    def test_a_login_does_not_replace_the_link(self):
        """Who may read a request, its sender included, still cannot sign for others."""
        self.env.flush_all()
        self.authenticate("rights_ann", "rights_ann")
        page = self.url_open(f"/sign_oca/document/{self.signer.id}/guess")
        self.assertIn("This link does not work", page.text)
        with mute_logger("odoo.http"):
            response = self.url_open(
                f"/sign_oca/sign/{self.signer.id}/guess",
                data=json.dumps(
                    {"jsonrpc": "2.0", "method": "call", "params": {"items": {}}}
                ),
                headers={"Content-Type": "application/json"},
            )
        self.assertNotIn(self.signer.access_token, response.text)
        self.signer.invalidate_recordset()
        self.assertFalse(self.signer.signed_on)

    def test_the_inbox_link_opens_for_the_signer(self):
        self.env.flush_all()
        url = f"/pan_sign/open/{self.signer.id}"
        self.authenticate("rights_ann", "rights_ann")
        self.assertEqual(self.url_open(url).status_code, 404)
        self.authenticate("rights_sam", "rights_sam")
        self.assertTrue(self.url_open(url).url.endswith(self.signer.access_url))

    def test_the_log_says_who_was_logged_in(self):
        self.env.flush_all()
        self.authenticate("rights_ann", "rights_ann")
        self.sign(self.signer)
        event = self.env["sign.oca.request.log"].search(
            [("request_id", "=", self.request.id), ("action", "=", "sign")]
        )
        self.assertEqual(event.uid, self.ann)
        self.assertEqual(event.partner_id, self.sam.partner_id)
        self.assertIn("logged in as", event._pan_who())

    def test_the_address_in_the_log_is_not_the_visitors_word(self):
        self.env.flush_all()
        self.url_open(
            f"/sign_oca/info/{self.signer.id}/{self.signer.access_token}",
            data=json.dumps({"jsonrpc": "2.0", "method": "call", "params": {}}),
            headers={
                "Content-Type": "application/json",
                "X-Forwarded-For": "203.0.113.9",
            },
        )
        event = self.env["sign.oca.request.log"].search(
            [("request_id", "=", self.request.id), ("action", "=", "view")]
        )
        self.assertTrue(event.ip)
        self.assertNotEqual(event.ip, "203.0.113.9")


@tagged("post_install", "-at_install")
class TestOwnSignature(RightsCase, TransactionCase):
    def test_nobody_reads_or_replaces_a_signature_through_its_file(self):
        """Odoo lets the administrator of the settings pass by the field."""
        picture = base64.b64encode(b"x")
        system = new_test_user(self.env, "rights_system", "base.group_system")
        for field in ("pan_sign_signature", "pan_sign_initials"):
            self.sam.sudo()[field] = signature_png().partition(",")[2]
            files = self.env["ir.attachment"]
            theirs = [
                ("res_model", "=", "res.users"),
                ("res_field", "=", field),
                ("res_id", "=", self.sam.id),
            ]
            file = files.search(theirs)
            self.assertTrue(file)
            for user in (system, self.sam):
                own = file.with_user(user)
                for call in (
                    lambda own=own: own.read(["datas"]),
                    lambda own=own: own.write({"datas": picture}),
                    lambda own=own: own.write({"res_field": False}),
                    lambda own=own: own.copy({"res_field": False}),
                    own.unlink,
                    lambda user=user, field=field: files.with_user(user).create(
                        {
                            "name": field,
                            "res_model": "res.users",
                            "res_id": user.id,
                            "res_field": field,
                            "datas": picture,
                        }
                    ),
                ):
                    with self.assertRaises(AccessError):
                        call()
                self.assertFalse(files.with_user(user).search(theirs))
                loose = files.with_user(user).create({"name": "x", "datas": picture})
                with self.assertRaises(AccessError):
                    loose.write(
                        {
                            "res_model": "res.users",
                            "res_id": self.sam.id,
                            "res_field": field,
                        }
                    )
            # A list of files by their id still opens.
            loose = files.create({"name": "y", "datas": picture})
            found = files.with_user(system).search([("id", "in", (file | loose).ids)])
            self.assertEqual(found, loose)
