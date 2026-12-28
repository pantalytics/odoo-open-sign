import base64
import hashlib
import json
from datetime import timedelta
from unittest.mock import patch

from freezegun import freeze_time
from lxml import etree

from odoo import fields, http
from odoo.addons.pan_sign.tests.common import sample_pdf, signature_png
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged


class SaleSignCase:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.email = "sender@example.com"
        cls.customer = cls.env["res.partner"].create(
            {"name": "Quote Customer", "email": "customer@example.com"}
        )
        product = cls.env["product.product"].create(
            {"name": "Consulting", "list_price": 100}
        )
        cls.order = cls.env["sale.order"].create(
            {
                "partner_id": cls.customer.id,
                "order_line": [(0, 0, {"product_id": product.id})],
            }
        )

    def send(self, **values):
        action = self.order.action_pan_sign_send()
        wizard = self.env["pan.sign.send"].with_context(**action["context"])
        wizard = wizard.create(values)
        with patch.object(
            type(wizard), "_pan_render_report", return_value=sample_pdf()
        ):
            wizard.action_send()
        return self.order._pan_sign_requests().sorted("id")[-1]

    def fill_in(self, request):
        values = {"signature": signature_png(), "text": "Quote Customer"}
        request.signer_ids.sudo().action_sign(
            {
                key: dict(item, value=values.get(item["field_type"]))
                for key, item in request.signatory_data.items()
            }
        )

    def notes(self):
        return self.order.message_ids.filtered(
            lambda m: "is of an earlier version" in (m.body or "")
        )

    def assertRefused(self, request):
        self.env.flush_all()
        self.env.invalidate_all()
        with self.assertRaisesRegex(
            UserError, "This quotation changed. Ask for a new one."
        ):
            self.fill_in(request)
        self.assertEqual(request.state, "0_sent")
        self.assertFalse(request.signer_ids.signed_on)

    def outdated(self):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.order.pan_sign_outdated


@tagged("post_install", "-at_install")
class TestSaleSign(SaleSignCase, TransactionCase):
    def test_send_quotation_for_signature(self):
        action = self.order.action_pan_sign_send()
        wizard = self.env["pan.sign.send"].with_context(**action["context"]).create({})
        self.assertEqual(wizard.report_id, self.env.ref("sale.action_report_saleorder"))
        self.assertEqual(wizard.source, "report")
        self.assertEqual(wizard.signer_ids.partner_id, self.customer)
        self.assertEqual(wizard.name, self.order.display_name)
        # Tests render reports as HTML; the PDF itself is wkhtmltopdf's job.
        with patch.object(
            type(wizard), "_pan_render_report", return_value=sample_pdf()
        ):
            wizard.action_send()
        self.assertEqual(self.order.pan_sign_request_count, 1)
        request = self.order._pan_sign_requests()
        self.assertEqual(request.record_ref, self.order)
        self.assertEqual(request.state, "0_sent")
        invite = self.env["mail.message"].search(
            [
                ("model", "=", "sale.order"),
                ("res_id", "=", self.order.id),
                ("partner_ids", "in", self.customer.ids),
            ]
        )
        self.assertEqual(len(invite), 1)
        view = self.order.action_pan_sign_view()
        self.assertEqual(view["res_id"], request.id)

    def waiting(self):
        self.env.flush_all()
        self.env.invalidate_all()
        return self.order.pan_sign_waiting_since

    def test_a_sent_quotation_says_so(self):
        self.assertFalse(self.waiting())
        with freeze_time("2026-03-02 10:00:00"):
            request = self.send()
        self.assertEqual(self.order.state, "sent")
        self.assertEqual(str(self.waiting()), "2026-03-02")
        self.assertEqual(self.order.pan_sign_waiting_for, "Quote Customer")
        request.action_pan_remind()
        self.assertEqual(str(self.waiting()), "2026-03-02", "a reminder moved it")
        self.fill_in(request)
        self.assertEqual(request.state, "2_signed")
        self.assertFalse(self.waiting())

    def test_waiting_ends_with_the_request(self):
        request = self.send()
        self.assertTrue(self.waiting())
        request.cancel()
        self.assertFalse(self.waiting())
        self.assertEqual(self.order.state, "sent", "the customer did get it")

    def test_another_document_is_not_the_quotation(self):
        """A drawing or terms, sent from the order: the quotation itself is not out."""
        attachment = self.env["ir.attachment"].create(
            {
                "name": "terms.pdf",
                "raw": sample_pdf(),
                "mimetype": "application/pdf",
                "res_model": "sale.order",
                "res_id": self.order.id,
            }
        )
        self.send(source="attachment", attachment_id=attachment.id)
        self.assertEqual(self.order.state, "draft")
        self.assertFalse(self.waiting())

    def test_a_confirmed_order_stays_confirmed(self):
        self.order.action_confirm()
        self.send()
        self.assertEqual(self.order.state, "sale")

    def test_send_is_not_the_loud_button_while_waiting(self):
        """Also for what was sent before this, which is still a draft."""
        arch = self.env["sale.order"].get_view(
            self.env.ref("sale.view_order_form").id, "form"
        )["arch"]
        button = etree.fromstring(arch).find(".//button[@id='quotation_send_primary']")
        # Another app may add its own reason after it.
        self.assertIn(
            "(state != 'draft') or (pan_sign_waiting_since)", button.get("invisible")
        )

    def test_a_quotation_that_changed(self):
        first = self.send()
        self.assertFalse(self.order.pan_sign_outdated)
        self.order.order_line.price_unit = 250
        self.order.invalidate_recordset(["pan_sign_outdated"])
        self.assertTrue(self.order.pan_sign_outdated)
        second = self.send()
        self.order.invalidate_recordset(["pan_sign_outdated"])
        self.assertFalse(self.order.pan_sign_outdated)
        self.assertEqual(first.state, "3_cancel", "the old price can still be signed")
        self.assertEqual(second.state, "0_sent")

    def test_a_cancelled_quotation_is_not_signed(self):
        request = self.send()
        self.order.action_cancel()
        self.assertEqual(request.state, "3_cancel")

    def test_a_deleted_quotation_is_not_signed(self):
        request = self.send()
        # Odoo wants a quotation that was sent to be cancelled first. This one was made
        # a draft again.
        self.order.state = "draft"
        self.order.unlink()
        self.assertEqual(request.state, "3_cancel")

    def test_a_colleague_sends_it_again(self):
        """One quotation, one price to sign, whoever sent the first."""
        first = self.send()
        colleague = self.env["res.users"].create(
            {
                "name": "Colleague",
                "login": "sign_colleague",
                "email": "colleague@example.com",
                "group_ids": [
                    (4, self.env.ref("sales_team.group_sale_salesman_all_leads").id),
                    (4, self.env.ref("sign_oca.sign_oca_group_user").id),
                ],
            }
        )
        order = self.order.with_user(colleague)
        action = order.action_pan_sign_send()
        wizard = (
            self.env["pan.sign.send"]
            .with_user(colleague)
            .with_context(**action["context"])
            .create({})
        )
        self.assertTrue(wizard.has_open and wizard.cancel_open)
        with patch.object(
            type(wizard), "_pan_render_report", return_value=sample_pdf()
        ):
            wizard.action_send()
        self.assertEqual(first.state, "3_cancel")

    def test_what_is_printed_and_changed(self):
        tax = self.env["account.tax"].create({"name": "T", "amount": 10})
        self.order.order_line.tax_ids = tax
        other = self.env["res.partner"].create({"name": "Other address"})
        self.send()
        self.assertFalse(self.outdated())
        tax.amount = 21
        self.order.action_update_taxes()
        self.order.order_line.tax_ids = tax
        self.assertTrue(self.outdated(), "the total is another one")
        for field, value in (
            ("partner_shipping_id", other.id),
            ("partner_invoice_id", other.id),
            ("client_order_ref", "PO 7"),
            ("commitment_date", "2027-03-01 10:00:00"),
        ):
            with self.subTest(field=field):
                self.send()
                self.assertFalse(self.outdated())
                self.order[field] = value
                self.assertTrue(self.outdated())

    def test_another_document_leaves_the_quotation_open(self):
        quote = self.send()
        other = self.send(
            source="upload", upload=base64.b64encode(sample_pdf()), name="Terms"
        )
        self.assertEqual(quote.state, "0_sent")
        again = self.send()
        self.assertEqual(quote.state, "3_cancel")
        self.assertEqual(other.state, "0_sent", "printing again replaces the print")
        self.assertEqual(again.state, "0_sent")

    def test_placing_fields_cancels_the_earlier_one_when_it_is_sent(self):
        first = self.send()
        second = self.send(placement="manual")
        self.assertEqual(second.state, "1_draft")
        self.assertEqual(first.state, "0_sent", "nothing took its place yet")
        second.add_item(
            {
                "field_id": self.env.ref("sign_oca.sign_field_signature").id,
                "page": 1,
                "position_x": 10,
                "position_y": 10,
                "width": 30,
                "height": 10,
            }
        )
        second.action_send()
        self.assertEqual(second.state, "0_sent")
        self.assertEqual(first.state, "3_cancel")

    def test_a_confirmed_quotation_gets_no_reminders(self):
        request = self.send()
        late = fields.Datetime.now() - timedelta(days=4)
        request.pan_last_sent = late
        self.order.action_confirm()
        cron = self.env["sign.oca.request"]._cron_pan_sign_reminders
        cron()
        self.assertEqual(request.pan_reminder_count, 0)
        self.assertEqual(request.state, "0_sent")
        self.assertTrue(request.signer_ids._pan_is_open())
        self.order._action_cancel()
        other = self.order.copy()
        self.order = other
        request = self.send()
        request.pan_last_sent = late
        cron()
        self.assertEqual(request.pan_reminder_count, 1)

    def test_a_changed_quotation_is_not_signed(self):
        request = self.send()
        self.order.order_line.price_unit = 150
        self.assertRefused(request)
        self.order.order_line.price_unit = 100
        self.fill_in(request)
        self.assertEqual(request.state, "2_signed")

    def test_confirmed_after_a_change_the_old_document_is_not_signed(self):
        request = self.send()
        self.order.order_line.price_unit = 150
        self.order.action_confirm()
        self.assertTrue(self.outdated())
        self.assertRefused(request)

    def test_a_changed_quotation_gets_no_reminders(self):
        request = self.send()
        request.pan_last_sent = fields.Datetime.now() - timedelta(days=4)
        self.order.order_line.price_unit = 150
        self.env["sign.oca.request"]._cron_pan_sign_reminders()
        self.assertEqual(request.pan_reminder_count, 0)
        with self.assertRaisesRegex(UserError, "This quotation changed"):
            request.action_pan_remind()

    def test_a_print_from_before_a_change_is_not_sent(self):
        request = self.send(placement="manual")
        request.add_item(
            {
                "field_id": self.env.ref("sign_oca.sign_field_signature").id,
                "page": 1,
                "position_x": 10,
                "position_y": 10,
                "width": 30,
                "height": 10,
            }
        )
        self.order.order_line.price_unit = 150
        with self.assertRaisesRegex(UserError, "This quotation changed"):
            request.action_send()

    def test_what_is_no_change(self):
        request = self.send()
        self.order.write(
            {
                "user_id": False,
                "origin": "Fair",
                "tag_ids": [(0, 0, {"name": "Spring"})],
                "signed_by": "Somebody",
            }
        )
        self.customer.write({"phone": "+31 20 555 0100", "name": "Quote Customer Ltd"})
        self.assertFalse(self.outdated())
        self.order.action_confirm()
        self.assertFalse(self.outdated())
        self.assertFalse(self.notes())
        self.fill_in(request)
        self.assertEqual(request.state, "2_signed")

    def test_a_customer_that_was_merged_is_no_change(self):
        stays = self.env["res.partner"].create(
            {"name": "Quote Customer", "email": "customer@example.com"}
        )
        request = self.send()
        changed = self.order.copy()
        first, self.order = self.order, changed
        other = self.send()
        changed.order_line.price_unit = 150
        self.order = first
        self.env["base.partner.merge.automatic.wizard"]._merge(
            [self.customer.id, stays.id], stays
        )
        self.env.invalidate_all()
        self.assertEqual(self.order.partner_id, stays)
        self.assertFalse(self.outdated())
        self.fill_in(request)
        self.assertEqual(request.state, "2_signed")
        self.assertRefused(other)

    def kept_before(self, order, down_payments=True):
        """What 19.0.1.1.0 kept of a quotation: fewer fields."""
        lines = order.order_line.sorted()
        if not down_payments:
            lines = lines.filtered(lambda line: not line.is_downpayment)
        says = [
            order.partner_id.id,
            order.currency_id.id,
            order.payment_term_id.id,
            str(order.validity_date or ""),
            str(order.note or ""),
            [
                [
                    line.display_type or "",
                    line.name or "",
                    line.product_uom_qty,
                    line.product_uom_id.id,
                    line.price_unit,
                    line.discount,
                    sorted(line.tax_ids.ids),
                ]
                for line in lines
            ],
        ]
        return hashlib.sha256(json.dumps(says).encode()).hexdigest()

    def test_opening_the_terms_is_no_change(self):
        """Odoo's editor leaves its mark, also when nothing was typed."""
        image = '<img src="/web/image/7-ab/logo.png">'
        for before, after in (
            ("<p>Net 30</p>", '<p data-oe-version="2.0">Net 30</p>'),
            ("<h1>Terms</h1><p>A</p>", '<h1 data-oe-version="2.0">Terms</h1><p>A</p>'),
            ("<p><b>A</b> b</p>", '<p data-oe-version="2.0"><strong>A</strong> b</p>'),
            ("<p>a<span>b</span></p>", '<div data-oe-version="2.0">ab<br></div>'),
            (
                '<p><a href="https://example.com/t">T</a></p>',
                '<p data-oe-version="2.0">\ufeff<a class="o_link" href="https://example.com/t">\ufeffT\ufeff</a>\ufeff</p>',
            ),
            (f"<p>{image}</p>", f'<div data-oe-version="2.0">{image}</div>'),
            (False, '<div data-oe-version="2.0"><br></div>'),
            ("<p><br></p>", False),
        ):
            with self.subTest(before=before):
                self.order.note = before
                request = self.send()
                self.order.note = after
                self.assertFalse(self.outdated())
        self.fill_in(request)
        self.assertEqual(request.state, "2_signed")

    def test_other_terms_are_a_change(self):
        for before, after in (
            ("<p>Net 30</p>", "<p>Net 60</p>"),
            ("<p>Net 30</p>", False),
            ("<p>Net 30</p>", "<p><s>Net 30</s></p>"),
            (
                '<p><a href="https://example.com/a">T</a></p>',
                '<p><a href="https://example.com/b">T</a></p>',
            ),
            (
                '<p><img src="/web/image/7-ab/logo.png"></p>',
                '<p><img src="/web/image/8-cd/logo.png"></p>',
            ),
            (
                '<p><img src="data:image/png;base64,AAAA"></p>',
                '<p><img src="data:image/png;base64,BBBB"></p>',
            ),
            ("<p>A</p>", '<p>A</p><p><img src="/web/image/7-ab/logo.png"></p>'),
        ):
            with self.subTest(before=before, after=after):
                self.order.note = before
                request = self.send()
                self.order.note = after
                self.assertTrue(self.outdated())
                self.assertRefused(request)

    def test_opening_the_other_fields_is_no_change(self):
        self.order.commitment_date = "2027-03-01 10:00:13"
        self.order.order_line.name = "Consulting\n\nTwo days "
        self.send()
        self.order.commitment_date = "2027-03-01 10:00:00"
        self.order.order_line.name = "Consulting\nTwo days"
        self.assertFalse(self.outdated())
        self.order.order_line.name = "Consulting\nTwo weeks"
        self.assertTrue(self.outdated())

    def kept_in_1_5_2(self, order):
        """What 19.0.1.1.1 and 19.0.1.1.2 kept: the terms as they are stored."""
        rounded = order.currency_id.round
        says = [
            order.partner_id.id,
            order.partner_invoice_id.id,
            order.partner_shipping_id.id,
            order.client_order_ref or "",
            str(order.commitment_date or ""),
            order.currency_id.id,
            rounded(order.amount_untaxed),
            rounded(order.amount_total),
            order.payment_term_id.id,
            str(order.validity_date or ""),
            str(order.note or ""),
            [
                [
                    line.display_type or "",
                    line.name or "",
                    line.product_uom_qty,
                    line.product_uom_id.id,
                    line.price_unit,
                    line.discount,
                    sorted(line.tax_ids.ids),
                ]
                for line in order.order_line.sorted()
                if not line.is_downpayment
            ],
        ]
        return hashlib.sha256(json.dumps(says).encode()).hexdigest()

    def test_a_request_from_the_version_before_still_signs(self):
        self.order.note = "<h1>Terms</h1><p>Net  30</p>"
        self.order.order_line.name = "Consulting\n\nTwo days "
        self.order.commitment_date = "2027-03-01 10:00:13"
        request = self.send()
        for kept in (self.kept_before, self.kept_in_1_5_2):
            request.sudo().pan_record_digest = kept(self.order)
            self.assertFalse(self.outdated())
        self.order.client_order_ref = "PO 7"
        self.assertRefused(request)
        self.order.client_order_ref = False
        self.fill_in(request)
        self.assertEqual(request.state, "2_signed")

    def test_nobody_guesses_a_price_from_the_digest(self):
        """A salesperson sends it, and who signs cannot read what it was made of."""
        seller = new_test_user(
            self.env,
            "digest_seller",
            groups="sales_team.group_sale_salesman_all_leads,sign_oca.sign_oca_group_user",
            email="seller@example.com",
        )
        self.order = self.order.with_user(seller)
        self.env = self.order.env
        request = self.send()
        self.assertTrue(request.sudo().pan_record_digest)
        with self.assertRaises(AccessError):
            request.read(["pan_record_digest"])

    def test_only_what_was_kept_is_compared(self):
        """An upgrade refuses nobody: a request has the fields of its own version."""
        request = self.send()
        request.sudo().pan_record_digest = self.kept_before(self.order)
        self.assertFalse(self.outdated())
        self.order.client_order_ref = "PO 7"
        self.assertFalse(self.outdated(), "this was not kept, so nobody knows")
        self.order.order_line.price_unit = 150
        self.assertTrue(self.outdated())
        self.assertRefused(request)
        request.sudo().pan_record_digest = False
        self.assertFalse(self.outdated())
        self.fill_in(request)
        self.assertEqual(request.state, "2_signed")

    def test_confirmed_with_another_total_than_was_signed(self):
        self.order.order_line.tax_ids = False
        request = self.send()
        self.fill_in(request)
        self.order.order_line.price_unit = 150
        self.order.action_confirm()
        self.assertEqual(self.order.state, "sale")
        self.assertIn(
            "Confirmed at 150.00. The signed document is of an earlier version.",
            self.notes().body,
        )
        self.assertEqual(self.notes().subtype_id, self.env.ref("mail.mt_note"))

    def test_confirmed_as_it_was_signed(self):
        self.fill_in(self.send())
        self.order.action_confirm()
        self.assertFalse(self.notes())


@tagged("post_install", "-at_install")
class TestSalePortal(SaleSignCase, HttpCase):
    def test_the_customer_declines_in_the_portal(self):
        self.order.require_signature = True
        request = self.send()
        token = self.order._portal_ensure_token()
        self.authenticate(None, None)
        self.url_open(
            f"/my/orders/{self.order.id}/decline?access_token={token}",
            data={
                "decline_message": "Too much",
                "csrf_token": http.Request.csrf_token(self),
            },
        )
        self.assertEqual(self.order.state, "cancel")
        self.assertEqual(request.state, "3_cancel")
        log = self.env["sign.oca.request.log"].search(
            [("request_id", "=", request.id), ("action", "=", "cancel")]
        )
        self.assertEqual(log.partner_id, self.customer)
        self.assertEqual(log.uid, self.env.ref("base.public_user"))
        said = request.message_ids.filtered(lambda m: "was cancelled" in m.body)
        self.assertEqual(said.author_id, self.customer)

    def test_the_customer_switches_an_option_on(self):
        if "is_optional" not in self.env["sale.order.line"]._fields:
            self.skipTest("Options are of Quotation Builder")
        self.order.write(
            {
                "order_line": [
                    (
                        0,
                        0,
                        {
                            "display_type": "line_section",
                            "name": "Options",
                            "is_optional": True,
                            "sequence": 90,
                        },
                    ),
                    (
                        0,
                        0,
                        {
                            "product_id": self.order.order_line.product_id.id,
                            "product_uom_qty": 0,
                            "sequence": 91,
                        },
                    ),
                ]
            }
        )
        option = self.order.order_line.sorted("sequence")[-1]
        request = self.send()
        total = self.order.amount_total
        self.assertFalse(self.outdated())
        self.make_jsonrpc_request(
            f"/my/orders/{self.order.id}/update_line_dict",
            {
                "line_id": option.id,
                "access_token": self.order._portal_ensure_token(),
                "input_quantity": 2,
            },
        )
        self.env.invalidate_all()
        self.assertGreater(self.order.amount_total, total)
        self.assertTrue(self.outdated())
        self.assertRefused(request)

    def page(self, request):
        signer = request.signer_ids.sudo()
        return self.url_open(f"/sign_oca/document/{signer.id}/{signer.access_token}")

    def test_the_page_says_that_the_quotation_changed(self):
        request = self.send()
        self.authenticate(None, None)
        self.assertNotIn("This quotation changed", self.page(request).text)
        self.order.order_line.price_unit = 150
        text = self.page(request).text
        self.assertIn("This quotation changed. Ask for a new one.", text)
        self.assertNotIn("not your turn", text)
        self.assertIn(f"Contact {request.user_id.name}", " ".join(text.split()))
        signer = request.signer_ids.sudo()
        answer = self.make_jsonrpc_request(
            f"/sign_oca/sign/{signer.id}/{signer.access_token}", {"items": {}}
        )
        self.assertEqual(answer["url"], signer.access_url, "the page tells why")
        self.assertFalse(signer.signed_on)

    def test_accepted_in_the_portal_at_another_total_than_was_signed(self):
        self.order.order_line.tax_ids = False
        self.fill_in(self.send())
        self.order.order_line.price_unit = 150
        self.accept()
        self.assertIn("Confirmed at 150.00.", self.notes().body)
        self.assertEqual(self.notes().author_id, self.env.ref("base.partner_root"))

    def test_accepted_in_the_portal_and_then_the_old_document(self):
        request = self.send()
        self.order.order_line.price_unit = 150
        self.accept()
        self.assertFalse(self.notes(), "nothing was signed")
        self.assertIn("This quotation changed.", self.page(request).text)
        self.assertRefused(request)

    def accept(self):
        self.order.write(
            {"require_signature": True, "require_payment": False, "state": "sent"}
        )
        token = self.order._portal_ensure_token()
        self.authenticate(None, None)
        self.make_jsonrpc_request(
            f"/my/orders/{self.order.id}/accept",
            {
                "access_token": token,
                "name": "Quote Customer",
                "signature": signature_png().partition(",")[2],
            },
        )
        self.env.invalidate_all()
        self.assertEqual(self.order.state, "sale")
