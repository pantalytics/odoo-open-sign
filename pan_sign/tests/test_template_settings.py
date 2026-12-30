from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, tagged

from .common import TemplateCase


@tagged("post_install", "-at_install")
class TestTemplateSettings(TemplateCase, TransactionCase):
    def test_a_star_of_ones_own(self):
        mine = self.template.with_user(self.bob)
        mine.pan_is_favorite = True
        self.template.invalidate_recordset()
        self.assertTrue(mine.pan_is_favorite)
        self.assertFalse(self.template.with_user(self.ann).pan_is_favorite)
        found = self.env["sign.oca.template"]
        domain = [("pan_is_favorite", "=", True)]
        self.assertIn(self.template, found.with_user(self.bob).search(domain))
        self.assertNotIn(self.template, found.with_user(self.ann).search(domain))
        mine.pan_is_favorite = False
        self.template.invalidate_recordset()
        self.assertFalse(mine.pan_is_favorite)
        with self.assertRaises(AccessError):
            mine.write({"pan_is_favorite": True, "name": "Mine"})
        self.template.pan_user_ids = self.ann
        with self.assertRaises(AccessError):
            mine.pan_is_favorite = True

    def test_counters_and_filters(self):
        signed, waiting = self.draft(), self.draft(self.bob.partner_id)
        (signed | waiting).action_send()
        self.sign_all(signed.signer_ids)
        self.template.invalidate_recordset()
        template = self.template.with_user(self.ann)
        self.assertEqual((template.pan_open_count, template.pan_signed_count), (1, 1))
        domain = [
            ("state", "=", "0_sent"),
            (
                "signer_ids",
                "any",
                [("partner_id.user_ids", "in", self.bob.id), ("signed_on", "=", False)],
            ),
        ]
        found = self.env["sign.oca.request"].with_user(self.bob).search(domain)
        self.assertEqual(found, waiting)

    def test_status_per_signer(self):
        template = self.make_template(self.role, self.other_role)
        request = self.draft(
            self.signer_a | self.signer_b, template=template, pan_in_order=True
        )
        signers = request.signer_ids.sorted("pan_sequence")
        self.assertEqual(signers.mapped("pan_status"), ["draft", "draft"])
        request.action_send()
        self.assertEqual(signers.mapped("pan_status"), ["waiting", "later"])
        self.sign_all(signers[0])
        self.assertEqual(signers.mapped("pan_status"), ["signed", "waiting"])
        request.cancel()
        self.assertEqual(signers.mapped("pan_status"), ["signed", "cancelled"])

    def test_duplicate(self):
        self.template.write({"pan_valid_days": 7, "pan_may_replace": True})
        copied = self.template.with_user(self.bob).copy()
        self.assertEqual(copied.name, "Lease (copy)")
        self.assertEqual(copied.pan_user_id, self.bob)
        self.assertEqual(copied.pan_valid_days, 7)
        self.assertEqual(copied.item_ids.role_id, self.role)
        self.assertEqual(copied.data, self.template.data)
        copied.item_ids.page = 1
        self.assertNotEqual(copied.item_ids, self.template.item_ids)
