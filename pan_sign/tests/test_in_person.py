import re
from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, new_test_user, tagged

from .common import SignerCase, TemplateCase, signature_png, words
from .test_mail_problem import mail_server


@tagged("post_install", "-at_install")
class TestInPerson(SignerCase, TemplateCase, HttpCase):
    def setUp(self):
        super().setUp()
        self.both = self.make_template(self.role, self.other_role)
        self.request = self.draft(
            self.signer_a | self.signer_b, template=self.both, pan_in_person=True
        )
        self.request.action_send()
        self.page = f"/pan_sign/in_person/{self.request.id}"

    def signer_of(self, partner):
        return self.request.signer_ids.sudo().filtered(
            lambda s: s.partner_id == partner
        )

    def hand_over(self, signer):
        """The sender presses the name of the signer, on their own device."""
        page = self.url_open(self.page)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text)[1]
        response = self.url_open(f"{self.page}/{signer.id}", data={"csrf_token": token})
        signer.invalidate_recordset()
        return response

    def sign_here(self, signer):
        base = f"{signer.id}/{signer.pan_person_token}"
        info = self.rpc(f"/sign_oca/info/{base}")
        items = {
            key: dict(item, value=signature_png())
            for key, item in info["items"].items()
            if item["role_id"] == info["role_id"]
        }
        return info, self.rpc(f"/sign_oca/sign/{base}", items=items)

    def test_one_after_another_on_one_device(self):
        ann, bob = self.signer_of(self.signer_a), self.signer_of(self.signer_b)
        self.assertFalse(self.mails_to(self.signer_a | self.signer_b))
        self.authenticate("make_ann", "make_ann")
        response = self.hand_over(ann)
        self.assertIn(ann.pan_person_token, response.url)
        info, result = self.sign_here(ann)
        # The link of the mail is nowhere on the device.
        for text in (
            response.text,
            str(info),
            str(result),
            self.url_open(result["url"]).text,
        ):
            self.assertNotIn(ann.access_token, text)
            self.assertNotIn(bob.access_token, text)
        self.assertIn(self.page, self.url_open(result["url"]).text)
        self.assertEqual(ann.pan_in_person_by, self.ann)
        self.assertEqual(ann.pan_status, "signed")
        told = self.mails_to(self.signer_a)
        self.assertIn("in person", told.body)
        self.assertFalse(self.mails_to(self.signer_b))
        self.hand_over(bob)
        self.sign_here(bob)
        self.assertEqual(self.request.state, "2_signed")
        self.assertFalse(self.request.pan_altered)
        audit = "".join(" ".join(words(self.request._pan_download()[1])[1:]).split())
        self.assertIn("Inperson,onthedeviceof", audit)
        self.assertNotIn("Apersonallinksent", audit)
        logs = self.logs(self.request)
        self.assertEqual(logs.mapped("action").count("pan_in_person"), 2)
        signed = logs.filtered(lambda line: line.action == "sign")
        self.assertTrue(all("In person" in line.pan_note for line in signed))

    def test_the_hash_covers_how_it_was_signed(self):
        ann = self.signer_of(self.signer_a)
        self.authenticate("make_ann", "make_ann")
        self.hand_over(ann)
        self.sign_here(ann)
        self.assertFalse(ann.altered_hash)
        ann.pan_in_person_by = False
        ann.invalidate_recordset()
        self.assertTrue(ann.altered_hash)

    def test_the_audit_trail_tells_them_apart(self):
        ann, bob = self.signer_of(self.signer_a), self.signer_of(self.signer_b)
        self.authenticate("make_ann", "make_ann")
        self.hand_over(ann)
        self.sign_here(ann)
        with mail_server():
            self.request.action_pan_remind()
        self.sign(bob)
        audit = "".join(" ".join(words(self.request._pan_download()[1])[1:]).split())
        self.assertIn("AnnSigner:Inperson", audit)
        self.assertIn("BobSigner:Apersonallinksent", audit)

    def test_only_where_the_sender_is_logged_in(self):
        ann = self.signer_of(self.signer_a)
        self.authenticate("make_ann", "make_ann")
        self.hand_over(ann)
        url = f"/sign_oca/content/{ann.id}/{ann.pan_person_token}"
        self.assertEqual(self.url_open(url).headers["Content-Type"], "application/pdf")
        ann.pan_person_until = fields.Datetime.now() - timedelta(minutes=1)
        self.env.flush_all()
        self.assertNotIn("pdf", self.url_open(url).headers["Content-Type"])
        ann.pan_person_until = fields.Datetime.now() + timedelta(minutes=10)
        self.env.flush_all()
        self.authenticate("make_bob", "make_bob")
        self.assertNotIn("pdf", self.url_open(url).headers["Content-Type"])
        self.assertEqual(self.url_open(self.page).status_code, 404)
        self.authenticate(None, None)
        self.assertNotIn("pdf", self.url_open(url).headers["Content-Type"])

    def test_not_for_a_request_that_was_mailed(self):
        request = self.draft()
        request.action_send()
        signer = request.signer_ids.sudo()
        with self.assertRaises(UserError):
            signer._pan_open_in_person(self.ann)
        with self.assertRaises(AccessError):
            request.action_pan_in_person()
        with self.assertRaises(UserError):
            request.pan_in_person = True
        with self.assertRaises(UserError):
            self.signer_of(self.signer_a)._pan_open_in_person(self.bob)
        self.authenticate("make_ann", "make_ann")
        self.assertEqual(
            self.url_open(f"/pan_sign/in_person/{request.id}").status_code, 404
        )

    def test_a_context_from_outside_says_nothing(self):
        """Over RPC anybody can send a context: it never gets in the log."""
        request = self.draft(self.ann.partner_id)
        request.action_send()
        signer = request.signer_ids.with_context(
            pan_in_person_by=self.bob.id, pan_person_token="x", pan_log_as={"uid": 1}
        )
        signer.action_sign(
            {
                key: dict(item, value=signature_png())
                for key, item in request.signatory_data.items()
            }
        )
        self.assertFalse(signer.sudo().pan_in_person_by)
        signed = self.logs(request).filtered(lambda line: line.action == "sign")
        self.assertEqual(signed.uid, self.ann)

    def test_the_sender_signs_too(self):
        request = self.draft(
            self.ann.partner_id | self.signer_b,
            template=self.both,
            pan_in_person=True,
            pan_in_order=True,
        )
        request.action_send()
        own = request.signer_ids.sudo().filtered(
            lambda s: s.partner_id == self.ann.partner_id
        )
        self.page = f"/pan_sign/in_person/{request.id}"
        self.authenticate("make_ann", "make_ann")
        self.assertNotIn("Bob Signer", self.url_open(self.page).text)
        self.assertIn(own.access_token, self.hand_over(own).url)
        self.sign(own)
        self.assertFalse(own.pan_in_person_by)
        self.assertFalse(self.mails_to(self.signer_b))
        self.assertIn("Bob Signer", self.url_open(self.page).text)

    def test_a_link_nobody_was_mailed(self):
        """A colleague opens it in Odoo and gives it to somebody else."""
        colleague = new_test_user(self.env, "gives_away", email="g@us.example.com")
        request = self.draft(
            self.signer_a | colleague.partner_id, template=self.both, pan_in_person=True
        )
        request.action_send()
        signer = request.signer_ids.sudo().filtered(
            lambda s: s.partner_id == colleague.partner_id
        )
        self.authenticate("gives_away", "gives_away")
        self.url_open(f"/pan_sign/open/{signer.id}")
        self.authenticate(None, None)
        signer.invalidate_recordset()
        self.assertTrue(signer.access_token)
        self.sign(signer)
        logs = self.logs(request)
        self.assertNotIn("sent to", signer._pan_identified(logs))
