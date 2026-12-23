from odoo import http
from odoo.exceptions import UserError
from odoo.tests import HttpCase, tagged

from .common import SignerCase


@tagged("post_install", "-at_install")
class TestRefuse(SignerCase, HttpCase):
    def refuse(self, signer, reason):
        self.authenticate(None, None)
        return self.url_open(
            f"/pan_sign/refuse/{signer.id}/{signer.access_token}",
            data={"reason": reason, "csrf_token": http.Request.csrf_token(self)},
        )

    def test_a_signer_refuses(self):
        request = self.send(self.signer_a | self.signer_b)
        first, second = request.signer_ids.sorted(lambda s: s.role_id.name)
        self.env.flush_all()
        info = self.rpc(f"/sign_oca/info/{first.id}/{first.access_token}")
        form = self.url_open(info["pan_sign"]["refuse_url"])
        self.assertIn("Refuse to sign", form.text)
        request.invalidate_recordset()
        self.assertEqual(request.state, "0_sent", "opening the page refuses nothing")

        page = self.refuse(first, "The price is <b>wrong</b>")
        self.assertIn("You refused to sign", page.text)
        self.env.invalidate_all()
        self.assertEqual(request.state, "3_cancel")
        self.assertEqual(request.pan_refusal, "Ann Signer: The price is <b>wrong</b>")
        log = self.env["sign.oca.request.log"].search(
            [("request_id", "=", request.id), ("action", "=", "pan_refused")]
        )
        self.assertEqual(log.signer_id, first)
        told = self.env["mail.message"].search([("subject", "=like", "Refused%")])
        self.assertEqual(told.partner_ids, request.user_id.partner_id)
        self.assertIn("price is &lt;b&gt;wrong", told.body)

        # Nobody signs or reads it after that.
        self.assertIn("can no longer be signed", self.url_open(second.access_url).text)
        content = f"/sign_oca/content/{second.id}/{second.access_token}"
        self.assertEqual(self.url_open(content).status_code, 404)
        with self.assertRaises(UserError):
            second.action_sign({})

    def test_refusing_needs_the_link_and_an_open_request(self):
        request = self.send(self.signer_a)
        signer = request.signer_ids
        self.env.flush_all()
        url = f"/pan_sign/refuse/{signer.id}/not-the-token"
        self.assertEqual(self.url_open(url).status_code, 404)
        self.sign(signer)
        self.refuse(signer, "Too late")
        self.env.invalidate_all()
        self.assertEqual(request.state, "2_signed")
        self.assertFalse(signer.pan_refused_on)
