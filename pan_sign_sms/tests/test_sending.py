"""The code goes along with every way to send and to sign."""

import re

from odoo.addons.pan_sign.tests.common import TemplateCase, signature_png, words
from odoo.exceptions import UserError
from odoo.tests import HttpCase, tagged

from ..models.pan_sign_auth_sms import masked
from .test_sms import NUMBER, SmsStepCase

OTHER = "+32456009988"


@tagged("post_install", "-at_install")
class TestSmsSending(SmsStepCase, TemplateCase, HttpCase):
    def setUp(self):
        super().setUp()
        self.belgium = self.env.ref("base.be")

    def in_person(self):
        request = self.draft(self.signer_a, pan_in_person=True)
        request.signer_ids.pan_extra_auth = "sms"
        request.action_send()
        return request, request.signer_ids.sudo()

    def hand_over(self, signer):
        self.authenticate("make_ann", "make_ann")
        page = f"/pan_sign/in_person/{signer.request_id.id}"
        token = re.search(
            r'name="csrf_token" value="([^"]+)"', self.url_open(page).text
        )
        self.url_open(f"{page}/{signer.id}", data={"csrf_token": token[1]})
        signer.invalidate_recordset()

    def press_here(self, signer, **params):
        """As press(), on the device of the sender."""
        base = f"{signer.id}/{signer.pan_person_token}"
        items = self.rpc(f"/sign_oca/info/{base}")["items"]
        for item in items.values():
            item["value"] = signature_png()
        result = self.rpc(f"/sign_oca/sign/{base}", items=items, **params)
        signer.invalidate_recordset()
        signer.request_id.invalidate_recordset()
        return result

    def test_in_person_takes_the_code_too(self):
        _request, signer = self.in_person()
        self.hand_over(signer)
        with self.mockSMSGateway(sms_allow_unlink=True):
            step = self.press_here(signer)["pan_extra"]
            self.assertEqual(step["method"], "sms")
            self.assertFalse(signer.signed_on)
            self.assertEqual(self._sms[0]["number"], NUMBER)
            self.press_here(signer, extra={"code": self.wrong()})
            self.assertFalse(signer.signed_on)
            self.press_here(signer, extra={"code": self.code()})
        self.assertTrue(signer.signed_on)
        self.assertEqual(signer.pan_in_person_by, self.ann)
        self.assertFalse(signer.altered_hash)
        text = "".join(" ".join(words(signer.request_id._pan_download()[1])).split())
        self.assertIn("Inperson,onthedeviceof", text)
        self.assertIn("codebySMSto", text)
        self.assertNotIn(NUMBER, text)

    def test_stopped_at_the_code_is_not_signed_in_person(self):
        request, signer = self.in_person()
        self.hand_over(signer)
        with self.mockSMSGateway(sms_allow_unlink=True):
            self.press_here(signer)
            self.assertFalse(signer.pan_in_person_by)
            # The same signer goes on with the link of a reminder, somewhere else.
            request.action_pan_remind()
            self.authenticate(None, None)
            signer.invalidate_recordset()
            self.press(signer, extra={"code": self.code()})
        self.assertTrue(signer.signed_on)
        self.assertFalse(signer.pan_in_person_by)

    def test_who_replaces_shows_a_code_too(self):
        request = self.draft(self.signer_a, pan_may_replace=True)
        request.signer_ids.pan_extra_auth = "sms"
        request.action_send()
        with self.assertRaises(UserError):
            request.signer_ids._pan_replace(self.signer_b.with_user(self.ann))
        self.signer_b.write({"phone": OTHER, "country_id": self.belgium.id})
        new = request.signer_ids._pan_replace(self.signer_b.with_user(self.ann))
        self.assertEqual(new.pan_extra_auth, "sms")
        self.assertEqual(new.pan_sms_number, OTHER)
        # Another number is an event in the log, as when it is read again by hand.
        log = self.logs(request).filtered(lambda x: x.action == "pan_sms_number")
        self.assertEqual(log.signer_id, new)
        self.assertIn(f"{NUMBER} > {OTHER}", log.pan_note)

    def many(self):
        wizard = self.env["pan.sign.many"].with_user(self.ann)
        return wizard.create(
            {
                "template_id": self.template.id,
                "partner_ids": [(6, 0, (self.signer_a | self.signer_b).ids)],
            }
        )

    def test_many_keep_the_step_of_the_role(self):
        self.role.pan_extra_auth = "sms"
        before = self.env["sign.oca.request"].search_count([])
        with self.assertRaises(UserError):
            self.many().action_send()
        self.assertEqual(self.env["sign.oca.request"].search_count([]), before)
        self.signer_b.write({"phone": OTHER, "country_id": self.belgium.id})
        action = self.many().action_send()
        signers = self.env["sign.oca.request"].search(action["domain"]).signer_ids
        self.assertEqual(signers.mapped("pan_extra_auth"), ["sms", "sms"])
        self.assertEqual(set(signers.mapped("pan_sms_number")), {NUMBER, OTHER})

    def test_a_template_in_the_send_window_keeps_it(self):
        self.role.pan_extra_auth = "sms"
        wizard = (
            self.env["pan.sign.send"]
            .with_user(self.ann)
            .with_context(pan_sign_no_record=True)
            .create(
                {"name": "T", "source": "template", "template_id": self.template.id}
            )
        )
        wizard._onchange_template_id()
        self.assertEqual(wizard.signer_ids.pan_extra_auth, "sms")
        wizard.signer_ids.write(
            {"partner_id": self.signer_a.id, "pan_extra_auth": False}
        )
        wizard.action_send()
        signer = self.env["sign.oca.request.signer"].search(
            [("partner_id", "=", self.signer_a.id)], order="id desc", limit=1
        )
        self.assertEqual(signer.pan_extra_auth, "sms")
        self.assertEqual(masked(signer.pan_sms_number), masked(NUMBER))
