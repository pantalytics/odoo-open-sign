import base64

from odoo.tests import TransactionCase, new_test_user, tagged

from ..hooks import decide_where_to_post
from .common import PanSignCase, signature_png


@tagged("post_install", "-at_install")
class TestWhere(PanSignCase, TransactionCase):
    """Messages and the signed PDF go on a record its sender may post on."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.reader = new_test_user(
            cls.env, "where_reader", "sign_oca.sign_oca_group_user"
        )
        cls.writer = new_test_user(
            cls.env,
            "where_writer",
            "sign_oca.sign_oca_group_user,base.group_partner_manager",
        )

    def send_as(self, user, record):
        wizard = (
            self.env["pan.sign.send"]
            .with_user(user)
            .with_context(active_model=record._name, active_id=record.id)
            .create(
                {
                    "source": "upload",
                    "upload": base64.b64encode(self.pdf),
                    "signer_ids": [(0, 0, {"partner_id": self.signer_a.id})],
                }
            )
        )
        action = wizard.action_send()
        request = self.env["sign.oca.request"].search(
            [("record_ref", "=", f"{record._name},{record.id}")], limit=1
        )
        self.assertEqual(request.state, "0_sent")
        return request, action

    def sign(self, request):
        values = {"signature": signature_png(), "text": "Ann"}
        request.signer_ids.action_sign(
            {
                key: dict(item, value=values[item["field_type"]])
                for key, item in request.signatory_data.items()
            }
        )
        self.assertEqual(request.state, "2_signed")

    def on(self, record):
        """The messages and the files a record has."""
        where = [("res_id", "=", record.id)]
        files = [("res_model", "=", record._name), ("res_field", "=", False)]
        return (
            self.env["mail.message"].search([("model", "=", record._name), *where]),
            self.env["ir.attachment"].search(files + where),
        )

    def check(self, user, record, posts):
        before = self.on(record)
        request, action = self.send_as(user, record)
        self.assertEqual(request.pan_posts_on_record, posts)
        request.with_user(user).action_pan_remind()
        self.sign(request)
        self.assertEqual(request.record_ref, record)
        file = request.pan_signed_attachment_id
        if posts:
            self.assertEqual(action["tag"], "display_notification")
            self.assertIn(file, self.on(record)[1])
            self.assertGreater(len(self.on(record)[0]), len(before[0]))
        else:
            self.assertEqual(action["res_id"], request.id)
            self.assertEqual(self.on(record), before)
            messages, files = self.on(request)
            self.assertIn(file, files)
            # The sender reads there what is not on the record.
            self.assertTrue(
                messages.with_user(user).filtered(lambda m: file in m.attachment_ids)
            )
            subjects = " ".join(messages.filtered("subject").mapped("subject"))
            for word in ("Reminder", "Signed by everyone", "Signed:"):
                self.assertIn(word, subjects)
        return request

    def test_a_record_the_sender_may_only_read(self):
        self.assertTrue(self.record.with_user(self.reader).has_access("read"))
        self.check(self.reader, self.record, posts=False)

    def test_a_user(self):
        self.check(self.reader, self.env.ref("base.user_admin"), posts=False)
        self.check(self.writer, self.reader, posts=False)

    def test_a_record_the_sender_may_change(self):
        self.check(self.writer, self.record, posts=True)

    def test_a_model_to_post_on_with_read_access(self):
        """The chatter has models where reading is enough to post."""
        self.patch(type(self.record), "_mail_post_access", "read")
        self.check(self.reader, self.record, posts=True)

    def test_rights_that_change_before_signing(self):
        """The rights at the moment of sending count, in both directions."""
        group = self.env.ref("base.group_partner_manager")
        may, _action = self.send_as(self.writer, self.record)
        self.writer.group_ids -= group
        self.assertFalse(self.record.with_user(self.writer).has_access("write"))
        self.sign(may)
        self.assertIn(may.pan_signed_attachment_id, self.on(self.record)[1])

        may_not, _action = self.send_as(self.reader, self.record)
        self.reader.group_ids += group
        before = self.on(self.record)
        self.sign(may_not)
        self.assertEqual(self.on(self.record), before)
        self.assertIn(may_not.pan_signed_attachment_id, self.on(may_not)[1])

    def test_requests_from_before(self):
        mine, _action = self.send_as(self.writer, self.record)
        theirs, _action = self.send_as(self.reader, self.record)
        closed, _action = self.send_as(self.reader, self.record)
        closed.cancel()
        requests = mine | theirs | closed
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE sign_oca_request SET pan_posts_on_record = NULL WHERE id IN %s",
            (tuple(requests.ids),),
        )
        self.env.invalidate_all()
        decide_where_to_post(self.env)
        self.assertEqual(
            [r.pan_posts_on_record for r in (mine, theirs, closed)],
            [True, False, True],
        )
