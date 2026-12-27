import base64
import re
from datetime import timedelta
from io import BytesIO

from odoo import fields
from odoo.addons.pan_sign.tests.common import PanSignCase, SignerCase, signature_png
from odoo.addons.pan_sign.tests.test_rights import RightsCase
from odoo.addons.sms.tests.common import SMSCase
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools.pdf import PdfReader

from ..models.pan_sign_auth_sms import CODES_A_DAY, CODES_AN_HOUR, TRIES, masked

NUMBER = "+32456001122"


class SmsStepCase(SignerCase, SMSCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.signer_a.write({"phone": NUMBER, "country_id": cls.env.ref("base.be").id})

    def ask(self, **line):
        line = {"partner_id": self.signer_a.id, "pan_extra_auth": "sms", **line}
        request = self.send(self.signer_a, signer_ids=[(0, 0, line)])
        self.env.flush_all()
        return request, request.signer_ids

    def press(self, signer, **params):
        """Press the button, with what the page sends along."""
        base = f"{signer.id}/{signer.access_token}"
        info = self.rpc(f"/sign_oca/info/{base}")
        items = info["items"]
        for item in items.values():
            kind = item["field_type"]
            item["value"] = signature_png() if kind == "signature" else "typed"
        result = self.rpc(f"/sign_oca/sign/{base}", items=items, **params)
        signer.request_id.invalidate_recordset()
        signer.invalidate_recordset()
        return result

    def code(self):
        return re.match(r"\d{6}", self._sms[-1]["body"])[0]

    def wrong(self):
        return f"{(int(self.code()) + 1) % 10**6:06d}"

    def actions(self, request):
        return (
            self.env["sign.oca.request.log"]
            .search([("request_id", "=", request.id)], order="id")
            .mapped("action")
        )


@tagged("post_install", "-at_install")
class TestSmsStep(SmsStepCase):
    def test_signing_takes_the_code(self):
        request, signer = self.ask()
        self.assertEqual(signer.pan_sms_number, NUMBER)
        with self.mockSMSGateway(sms_allow_unlink=True):
            step = self.press(signer)["pan_extra"]
            self.assertEqual(step["method"], "sms")
            self.assertEqual(step["number"], masked(NUMBER))
            self.assertNotIn(NUMBER, str(step))
            self.assertFalse(signer.signed_on)
            self.assertEqual(request.state, "0_sent")
            self.assertEqual(self._sms[0]["number"], NUMBER)
            self.assertIn("url", self.press(signer, extra={"code": self.code()}))
        self.assertTrue(signer.signed_on)
        self.assertEqual(request.state, "2_signed")
        actions = self.actions(request)
        self.assertLess(actions.index("pan_sms_sent"), actions.index("sign"))
        self.assertIn("pan_sms_confirmed", actions)

    def test_the_audit_trail_has_the_number_masked(self):
        request, signer = self.ask()
        with self.mockSMSGateway(sms_allow_unlink=True):
            self.press(signer)
            self.press(signer, extra={"code": self.code()})
        pdf = PdfReader(BytesIO(base64.b64decode(request.pan_signed_pdf)))
        text = " ".join(" ".join(p.extract_text() for p in pdf.pages).split())
        self.assertIn("Code sent by SMS", text)
        self.assertIn("code by SMS to +32", text)
        self.assertNotIn(NUMBER, text.replace(" ", ""))
        self.assertNotIn(NUMBER[3:-2], text.replace(" ", ""))
        self.assertIn(fields.Datetime.to_string(signer.pan_sms_sent_on), text)
        notes = self.env["sign.oca.request.log"].search(
            [("request_id", "=", request.id), ("action", "=", "pan_sms_sent")]
        )
        self.assertEqual(notes.pan_note, NUMBER)

    def test_nothing_else_signs(self):
        """What somebody can send without the phone."""
        request, signer = self.ask()
        with self.mockSMSGateway(sms_allow_unlink=True):
            answers = (
                {"code": "000000"},
                {"code": ""},
                {"code": None, "done": True},
                {"code": True},
                {"code": ["1"]},
                {"code": {"a": 1}},
                "123456",
                True,
                ["code"],
            )
            for answer in answers:
                self.assertIn("pan_extra", self.press(signer, extra=answer), answer)
                self.assertFalse(signer.signed_on)
        self.assertEqual(request.state, "0_sent")
        # Nor does the signing call without any of it say the code.
        self.assertFalse(re.search(r"\d{6}", str(self.press_quietly(signer))))

    def press_quietly(self, signer):
        with self.mockSMSGateway(sms_allow_unlink=True):
            return self.press(signer)["pan_extra"]["error"]

    def test_five_tries(self):
        _request, signer = self.ask()
        with self.mockSMSGateway(sms_allow_unlink=True):
            self.press(signer)
            code, wrong = self.code(), self.wrong()
            for number in range(TRIES):
                step = self.press(signer, extra={"code": wrong})["pan_extra"]
                self.assertEqual(step["new"], number == TRIES - 1)
            # The right one is too late.
            step = self.press(signer, extra={"code": code})["pan_extra"]
            self.assertTrue(step["new"])
            self.assertFalse(signer.signed_on)
            self.assertEqual(len(self._sms), 1)
            self.press(signer, extra={"again": True})
            self.assertEqual(len(self._sms), 2)
            self.press(signer, extra={"code": self.code()})
        self.assertTrue(signer.signed_on)

    def test_ten_minutes(self):
        _request, signer = self.ask()
        with self.mockSMSGateway(sms_allow_unlink=True):
            self.press(signer)
            code = self.code()
            signer.sudo().pan_sms_sent_on -= timedelta(minutes=10, seconds=1)
            self.env.flush_all()
            step = self.press(signer, extra={"code": code})["pan_extra"]
            self.assertTrue(step["new"])
        self.assertFalse(signer.signed_on)

    def test_an_older_code_does_not_work(self):
        _request, signer = self.ask()
        with self.mockSMSGateway(sms_allow_unlink=True):
            self.press(signer)
            old = self.code()
            while True:
                self.press(signer, extra={"again": True})
                if self.code() != old:
                    break
            self.press(signer, extra={"code": old})
        self.assertFalse(signer.signed_on)

    def test_pressing_twice_sends_one_code(self):
        _request, signer = self.ask()
        with self.mockSMSGateway(sms_allow_unlink=True):
            self.press(signer)
            self.press(signer)
            self.assertEqual(len(self._sms), 1)

    def test_not_more_codes_than_this(self):
        _request, signer = self.ask()
        with self.mockSMSGateway(sms_allow_unlink=True):
            for _number in range(CODES_AN_HOUR + 2):
                step = self.press(signer, extra={"again": True})["pan_extra"]
            self.assertEqual(len(self._sms), CODES_AN_HOUR)
            self.assertIn("hour", step["error"])
            # The last code still works.
            self.press(signer, extra={"code": self.code()})
        self.assertTrue(signer.signed_on)

    def test_not_more_codes_a_day(self):
        _request, signer = self.ask()
        self.env["sign.oca.request.log"].sudo().create(
            [
                {
                    "request_id": signer.request_id.id,
                    "signer_id": signer.id,
                    "action": "pan_sms_sent",
                    "date": fields.Datetime.now() - timedelta(hours=5),
                }
                for _number in range(CODES_A_DAY)
            ]
        )
        self.env.flush_all()
        with self.mockSMSGateway(sms_allow_unlink=True):
            step = self.press(signer)["pan_extra"]
            self.assertFalse(self._sms)
        self.assertIn("tomorrow", step["error"])

    def test_no_credits_is_waiting(self):
        """It is not skipped: the signer waits and the sender knows, once."""
        request, signer = self.ask()
        with self.mockSMSGateway(sms_allow_unlink=True, sim_error="credit"):
            for _number in range(3):
                step = self.press(signer, extra={"again": True})["pan_extra"]
                self.assertIn("cannot sign yet", step["error"])
                self.assertTrue(step["new"])
        self.assertFalse(signer.signed_on)
        self.assertIn("pan_sms_failed", self.actions(request))
        self.assertNotIn("pan_sms_sent", self.actions(request))
        told = self.env["mail.message"].search(
            [("subject", "=", f"Code by SMS not sent: {request.name}")]
        )
        self.assertEqual(told.partner_ids, self.env.user.partner_id)
        with self.mockSMSGateway(sms_allow_unlink=True):
            self.press(signer)
            self.press(signer, extra={"code": self.code()})
        self.assertTrue(signer.signed_on)

    def test_the_service_is_down(self):
        _request, signer = self.ask()
        for error in ("jsonrpc_exception", "server_error", "unregistered"):
            with self.mockSMSGateway(sms_allow_unlink=True, sim_error=error):
                step = self.press(signer)["pan_extra"]
                self.assertIn("cannot sign yet", step["error"], error)
        self.assertFalse(signer.signed_on)

    def test_the_code_stays_nowhere(self):
        request, signer = self.ask()
        with self.mockSMSGateway(sms_allow_unlink=True):
            self.press(signer)
            code = self.code()
        self.assertFalse(self.env["sms.sms"].search([("number", "=", NUMBER)]))
        self.assertNotIn(code, signer.sudo().pan_sms_code_hash)
        logs = self.env["sign.oca.request.log"].search(
            [("request_id", "=", request.id)]
        )
        self.assertNotIn(code, " ".join(logs.mapped(lambda x: x.pan_note or "")))

    def test_another_number_on_the_contact_is_not_used(self):
        """Such as by the signer in the portal, or who has their login there."""
        request, signer = self.ask()
        self.signer_a.phone = "+32456998877"
        self.env.flush_all()
        with self.mockSMSGateway(sms_allow_unlink=True):
            self.press(signer)
            self.assertEqual(self._sms[-1]["number"], NUMBER)
            old = self.code()
            # The sender says so.
            signer.action_pan_sms_number()
            self.env.flush_all()
            self.press(signer, extra={"code": old})
            self.assertFalse(signer.signed_on)
            self.press(signer, extra={"again": True})
            self.assertEqual(self._sms[-1]["number"], "+32456998877")
        self.assertIn("pan_sms_number", self.actions(request))

    def test_no_code_for_a_field_that_is_not_right(self):
        _request, signer = self.ask()
        base = f"{signer.id}/{signer.access_token}"
        with self.mockSMSGateway(sms_allow_unlink=True):
            response = self.url_open(
                f"/sign_oca/sign/{base}",
                json={"params": {"items": {}}},
            )
            self.assertIn("error", response.json())
            self.assertFalse(self._sms)

    def test_without_the_app_nobody_signs(self):
        _request, signer = self.ask()
        self.env.cr.execute(
            "UPDATE sign_oca_request_signer SET pan_extra_auth = 'gone' WHERE id = %s",
            [signer.id],
        )
        signer.invalidate_recordset()
        base = f"{signer.id}/{signer.access_token}"
        items = self.rpc(f"/sign_oca/info/{base}")["items"]
        for item in items.values():
            kind = item["field_type"]
            item["value"] = signature_png() if kind == "signature" else "typed"
        response = self.url_open(
            f"/sign_oca/sign/{base}", json={"params": {"items": items}}
        )
        self.assertIn("not installed", str(response.json()["error"]))
        signer.invalidate_recordset()
        self.assertFalse(signer.signed_on)

    def test_who_has_no_extra_step_signs_as_before(self):
        request, signer = self.ask(pan_extra_auth=False)
        with self.mockSMSGateway(sms_allow_unlink=True):
            self.assertIn("url", self.press(signer))
            self.assertFalse(self._sms)
        self.assertEqual(request.state, "2_signed")


@tagged("post_install", "-at_install")
class TestSmsSending(PanSignCase, TransactionCase):
    def sms_line(self, partner):
        return [(0, 0, {"partner_id": partner.id, "pan_extra_auth": "sms"})]

    def test_no_number_is_told_to_the_sender(self):
        for phone in (False, "12"):
            self.signer_a.phone = phone
            with self.assertRaisesRegex(UserError, "Ann Signer.*phone number"):
                self.send(self.signer_a, signer_ids=self.sms_line(self.signer_a))

    def test_the_role_asks_for_it(self):
        """Who sends can ask more than the role, not less."""
        role = self.env.ref("pan_sign.sign_role_signer_1")
        role.pan_extra_auth = "sms"
        with self.assertRaises(UserError):
            self.send(self.signer_a)
        self.signer_a.phone = NUMBER
        signer = self.send(self.signer_a).signer_ids
        self.assertEqual(signer.pan_extra_auth, "sms")
        self.assertEqual(signer.pan_sms_number, NUMBER)

    def test_left_out_in_the_draft(self):
        role = self.env.ref("pan_sign.sign_role_signer_1")
        role.pan_extra_auth = "sms"
        self.signer_a.phone = NUMBER
        request = self.env["sign.oca.request"].browse(
            self.env["pan.sign.send"]
            .create(
                {
                    "name": "Draft",
                    "source": "upload",
                    "upload": base64.b64encode(self.pdf),
                    "placement": "page",
                    "signer_ids": [(0, 0, {"partner_id": self.signer_a.id})],
                }
            )
            .action_send()["res_id"]
        )
        draft = request.copy()
        draft.signatory_data = request.signatory_data
        draft.signer_ids.pan_extra_auth = False
        draft.action_send()
        self.assertEqual(draft.signer_ids.pan_extra_auth, "sms")

    def test_after_uninstalling_the_app(self):
        """Nobody can be asked for a code then: not by the role, not in a draft. Who was
        asked already still cannot sign without one."""
        self.signer_a.phone = NUMBER
        sent = self.send(self.signer_a, signer_ids=self.sms_line(self.signer_a))
        draft, later = sent.copy(), sent.copy()
        later.signatory_data = sent.signatory_data
        later._pan_schedule(fields.Datetime.now() + timedelta(days=1))
        role = self.env.ref("pan_sign.sign_role_signer_1")
        role.pan_extra_auth = "sms"
        for value in self.env["ir.model.fields.selection"].search(
            [("field_id.name", "=", "pan_extra_auth"), ("value", "=", "sms")]
        ):
            value._process_ondelete()
        self.env.invalidate_all()
        self.assertFalse(role.pan_extra_auth)
        self.assertFalse(draft.signer_ids.pan_extra_auth)
        self.assertEqual(sent.signer_ids.pan_extra_auth, "sms")
        self.assertEqual(later.signer_ids.pan_extra_auth, "sms")

    def test_a_copy_starts_without_a_code(self):
        self.signer_a.phone = NUMBER
        request = self.send(self.signer_a, signer_ids=self.sms_line(self.signer_a))
        request.signer_ids.sudo().pan_sms_code_hash = "x"
        draft = request.copy()
        self.assertEqual(draft.signer_ids.pan_extra_auth, "sms")
        self.assertFalse(draft.signer_ids.sudo().pan_sms_code_hash)
        self.assertFalse(draft.signer_ids.pan_sms_number)


@tagged("post_install", "-at_install")
class TestSmsRights(RightsCase, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.signer.sudo().write({"pan_extra_auth": "sms", "pan_sms_number": NUMBER})

    def test_only_the_server_writes_what_was_shown(self):
        signer = self.signer.with_user(self.ann)
        values = (
            {"pan_sms_number": "+32456998877"},
            {"pan_sms_code_hash": "x"},
            {"pan_sms_tries": 0},
            {"pan_sms_sent_on": fields.Datetime.now()},
            {"pan_identified_by": "code by SMS"},
        )
        for vals in values:
            with self.assertRaises(AccessError):
                signer.write(vals)
        with self.assertRaises(UserError):
            signer.pan_extra_auth = False
        for user in (self.ann, self.boss, self.admin):
            with self.assertRaises(AccessError):
                self.signer.with_user(user).read(["pan_sms_code_hash"])

    def test_the_signer_does_not_choose_the_number(self):
        self.sam.partner_id.phone = "+32456998877"
        for user in (self.sam, self.bob, self.pat):
            with self.assertRaises(AccessError):
                self.signer.with_user(user).action_pan_sms_number()
        self.signer.with_user(self.ann).action_pan_sms_number()
        self.assertEqual(self.signer.pan_sms_number, "+32456998877")

    def test_by_rpc_as_a_colleague(self):
        """A colleague signs over RPC, without the page: the same question."""
        signer = self.signer.with_user(self.sam)
        values = {"signature": signature_png(), "text": "Sam"}
        items = {
            key: dict(item, value=values.get(item["field_type"]))
            for key, item in self.request.signatory_data.items()
        }
        signer.sudo().write(
            {
                "pan_sms_code_hash": self.env["pan.sign.auth.sms"]._hash(
                    signer.sudo(), "123456"
                ),
                "pan_sms_sent_on": fields.Datetime.now(),
            }
        )
        self.assertIn("pan_extra", signer.action_sign(items))
        wrong = signer.with_context(pan_extra={"code": "654321"}).action_sign(items)
        self.assertIn("pan_extra", wrong)
        self.assertFalse(signer.signed_on)
        signer.with_context(pan_extra={"code": "123456"}).action_sign(items)
        self.assertTrue(self.signer.signed_on)
        self.assertIn("code by SMS", self.signer.pan_identified_by)
