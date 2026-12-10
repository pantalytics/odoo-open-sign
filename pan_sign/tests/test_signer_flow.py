import base64
import json
from io import BytesIO

from odoo.tests import HttpCase, tagged
from odoo.tools.pdf import PdfReader

from ..models import pdf_pages
from .common import PanSignCase, signature_png


@tagged("post_install", "-at_install")
class TestSignerFlow(PanSignCase, HttpCase):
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

    def test_signer_flow_attaches_signed_pdf_with_audit_trail(self):
        request = self.send(self.signer_a)
        signer = request.signer_ids
        self.env.flush_all()

        # The link from the mail opens the signing page, without logging in.
        page = self.url_open(signer.access_url)
        self.assertEqual(page.status_code, 200)
        content = self.url_open(f"/sign_oca/content/{signer.id}/{signer.access_token}")
        self.assertEqual(content.headers["Content-Type"], "application/pdf")

        info = self.sign(signer, overrides={"signature": {"position_x": 90, "page": 1}})
        self.assertEqual(info["pan_sign"]["document"], request.name)
        self.assertEqual(info["pan_sign"]["signer"], "Ann Signer")
        self.assertTrue(info["partner"]["pan_date"])

        request.invalidate_recordset()
        signer.invalidate_recordset()
        self.assertEqual(request.state, "2_signed")
        self.assertTrue(signer.signed_on)

        # Only the values came from the browser: the date is the server's, the
        # signature stayed where it was placed.
        items = {
            i["field_type"] + str(i["field_id"]): i
            for i in request.signatory_data.values()
        }
        date_item = items["text" + str(self.env.ref("pan_sign.sign_field_date").id)]
        self.assertEqual(date_item["value"], info["partner"]["pan_date"])
        sig_item = items[
            "signature" + str(self.env.ref("sign_oca.sign_field_signature").id)
        ]
        self.assertEqual(sig_item["position_x"], 10)
        self.assertNotEqual(sig_item["page"], 1)

        # The signed PDF, audit trail last, is on the record and in its chatter.
        attachment = request.pan_signed_attachment_id
        self.assertEqual(
            (attachment.res_model, attachment.res_id), ("res.partner", self.record.id)
        )
        self.assertIn("(signed)", attachment.name)
        signed = base64.b64decode(request.data)
        self.assertEqual(
            pdf_pages.page_count(attachment.raw), pdf_pages.page_count(signed) + 1
        )
        self.assertEqual(request.pan_signed_hash, pdf_pages.sha256(signed))
        audit = PdfReader(BytesIO(attachment.raw)).pages[-1].extract_text()
        self.assertIn("Audit trail", audit)
        self.assertIn(request.pan_original_hash, audit)
        self.assertIn("eIDAS", audit)
        self.assertIn("PanSignTest/1.0", audit)
        posted = self.record.message_ids.filtered(
            lambda m: attachment in m.attachment_ids
        )
        self.assertTrue(posted)

        # The audit log has the signer's IP and browser.
        sign_log = self.env["sign.oca.request.log"].search(
            [("request_id", "=", request.id), ("action", "=", "sign")]
        )
        self.assertEqual(sign_log.pan_user_agent, "PanSignTest/1.0")
        self.assertTrue(sign_log.ip)
        self.assertIn(
            "pan_completed",
            self.env["sign.oca.request.log"]
            .search([("request_id", "=", request.id)])
            .mapped("action"),
        )

        # The signer gets the copy, and their link now offers the download.
        copy = self.env["mail.message"].search(
            [
                ("model", "=", "res.partner"),
                ("res_id", "=", self.record.id),
                ("subject", "like", "Signed:"),
            ]
        )
        self.assertEqual(copy.partner_ids, self.signer_a)
        self.assertEqual(copy.attachment_ids, attachment)
        done = self.url_open(signer.access_url)
        self.assertIn(f"/pan_sign/signed/{signer.id}/", done.text)
        download = self.url_open(f"/pan_sign/signed/{signer.id}/{signer.access_token}")
        self.assertEqual(download.content, attachment.raw)
        self.assertEqual(
            self.url_open(f"/pan_sign/signed/{signer.id}/wrong-token").status_code, 404
        )

    def test_two_signers_complete_only_after_both(self):
        request = self.send(self.signer_a | self.signer_b)
        self.env.flush_all()
        first, second = request.signer_ids.sorted(lambda s: s.role_id.name)
        self.sign(first)
        request.invalidate_recordset()
        self.assertEqual(request.state, "0_sent")
        self.assertFalse(request.pan_signed_attachment_id)
        self.sign(second)
        request.invalidate_recordset()
        self.assertEqual(request.state, "2_signed")
        self.assertTrue(request.pan_signed_attachment_id)
        self.assertEqual(len(request.signer_ids.filtered("signed_on")), 2)
