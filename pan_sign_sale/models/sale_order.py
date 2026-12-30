import json

from lxml import etree, html

from odoo import api, fields, models
from odoo.addons.pan_sign.models import pdf_pages
from odoo.tools import html2plaintext
from odoo.tools.misc import formatLang


def _digest(says):
    return pdf_pages.sha256(json.dumps(says).encode())


def _words(text):
    """Without the spaces, empty lines and invisible marks an editor adds."""
    return " ".join(pdf_pages.plain(text).split())


def _html_words(value):
    """What the terms say, with the links and pictures in them. Odoo's editor rewrites
    the tags when somebody only looks: its version on the first one, other spans."""
    if not value:
        return ""
    tree = html.fromstring(f"<div>{value}</div>")
    etree.strip_tags(tree, "font", "span", "u")
    for node in tree.iter(etree.Element):
        for name in set(node.attrib) - {"href", "src"}:
            del node.attrib[name]
        if node.tag in ("del", "s", "strike"):
            # Struck out says the opposite, and plain text does not have it.
            node.text = f"~{node.text or ''}"
            node.tail = f"~{node.tail or ''}"
    return _words(html2plaintext(etree.tostring(tree, encoding="unicode")))


class SaleOrder(models.Model):
    _name = "sale.order"
    _inherit = ["sale.order", "pan.sign.mixin"]

    pan_sign_outdated = fields.Boolean(compute="_compute_pan_sign_outdated")
    pan_sign_waiting_since = fields.Date(
        string="Waiting for signature since", compute="_compute_pan_sign_waiting"
    )
    pan_sign_waiting_for = fields.Char(
        string="Waiting for", compute="_compute_pan_sign_waiting"
    )

    def _pan_sign_default_report(self):
        quotation = self.env.ref(
            "sale.action_report_saleorder", raise_if_not_found=False
        )
        return quotation or super()._pan_sign_default_report()

    def _pan_sign_replaces_open(self):
        return True

    def _pan_sign_reminds(self):
        """The customer agreed already, in the portal or to whoever confirmed it."""
        return self.state != "sale"

    def _pan_sign_digest(self):
        """What the customer agrees to: who, what, how much and until when."""
        self.ensure_one()
        order = self.sudo()
        # Other fields here make another digest of every quotation that is out for
        # signature: add the list as it was to _pan_sign_digests_before.
        return _digest(
            [
                order.partner_id.id,
                order.partner_invoice_id.id,
                order.partner_shipping_id.id,
                _words(order.client_order_ref),
                # Without the seconds, which the form does not show.
                str(order.commitment_date or "")[:16],
                order.currency_id.id,
                order.currency_id.round(order.amount_untaxed),
                order.currency_id.round(order.amount_total),
                order.payment_term_id.id,
                str(order.validity_date or ""),
                _html_words(order.note),
                # Invoicing a down payment adds lines that change nothing here.
                [
                    [line[0], _words(line[1]), *line[2:]]
                    for line in order._pan_says_lines()
                ],
            ]
        )

    def _pan_sign_digests_before(self):
        """What earlier versions kept of the quotation as it is now."""
        self.ensure_one()
        order = self.sudo()
        end = [
            order.payment_term_id.id,
            str(order.validity_date or ""),
            str(order.note or ""),
        ]
        # 19.0.1.1.0, which had the lines of down payments as well.
        start = [order.partner_id.id, order.currency_id.id]
        yield _digest([*start, *end, order._pan_says_lines(down_payments=True)])
        yield _digest([*start, *end, order._pan_says_lines()])
        # 19.0.1.1.1 and 19.0.1.1.2
        start = [
            order.partner_id.id,
            order.partner_invoice_id.id,
            order.partner_shipping_id.id,
            order.client_order_ref or "",
            str(order.commitment_date or ""),
            order.currency_id.id,
            order.currency_id.round(order.amount_untaxed),
            order.currency_id.round(order.amount_total),
        ]
        yield _digest([*start, *end, order._pan_says_lines()])

    def _pan_says_lines(self, down_payments=False):
        return [
            [
                line.display_type or "",
                line.name or "",
                line.product_uom_qty,
                line.product_uom_id.id,
                line.price_unit,
                line.discount,
                sorted(line.tax_ids.ids),
            ]
            for line in self.order_line.sorted()
            if down_payments or not line.is_downpayment
        ]

    def _pan_sign_changed(self, digest):
        """A request is compared with the fields its own version kept."""
        return (
            super()._pan_sign_changed(digest)
            and digest not in self._pan_sign_digests_before()
        )

    def _pan_sign_changed_text(self):
        return self.env._("This quotation changed. Ask for a new one.")

    @api.depends("state", "order_line", "amount_total")
    def _compute_pan_sign_outdated(self):
        """The customer has, or signed, another quotation than this one."""
        for order in self:
            last = order.sudo()._pan_sign_requests() if order.id else order.browse()
            last = last.filtered(
                lambda r: r.pan_record_digest and r.state in ("0_sent", "2_signed")
            ).sorted("id")[-1:]
            order.pan_sign_outdated = bool(
                last
                and (last.state == "0_sent" or order.state in ("draft", "sent"))
                and order.state != "cancel"
                and order._pan_sign_changed(last.pan_record_digest)
            )

    @api.depends("state")
    @api.depends_context("tz")
    def _compute_pan_sign_waiting(self):
        """The print of the quotation that is out: since when, and who has to sign."""
        for order in self:
            waiting = order.sudo()._pan_sign_requests() if order.id else []
            waiting = (
                waiting
                and waiting.filtered(
                    lambda r: r.state == "0_sent" and r.pan_printed == "yes"
                ).sorted("id")[-1:]
            )
            if not waiting or order.state not in ("draft", "sent"):
                order.pan_sign_waiting_since = order.pan_sign_waiting_for = False
                continue
            # Not the last time it was mailed, which a reminder moves.
            sent = order.env["sign.oca.request.log"].sudo()
            sent = sent.search(
                [("request_id", "=", waiting.id), ("action", "=", "validate")], limit=1
            )
            since = sent.date or waiting.pan_last_sent or waiting.create_date
            order.pan_sign_waiting_since = fields.Date.context_today(order, since)
            order.pan_sign_waiting_for = ", ".join(
                waiting._pan_unsigned().mapped("partner_id.name")
            )

    def _pan_sign_sent(self, request):
        """The customer has the quotation, as after Odoo's own Send."""
        if (
            request.sudo().pan_printed == "yes"
            and self.state == "draft"
            and self.has_access("write")
        ):
            self.action_quotation_sent()

    def _action_confirm(self):
        result = super()._action_confirm()
        for order in self:
            signed = order.sudo()._pan_sign_requests().sorted("id")
            signed = signed.filtered(lambda r: r.state == "2_signed")[-1:]
            if signed and order._pan_sign_changed(signed.pan_record_digest):
                order._pan_sign_note_earlier()
        return result

    def _pan_sign_note_earlier(self):
        self.ensure_one()
        digits = self.currency_id.decimal_places
        self.sudo().message_post(
            body=self._pan_sign_for_sender().env._(
                "Confirmed at %(total)s. The signed document is of an earlier version.",
                total=formatLang(self.env, self.amount_total, digits=digits),
            ),
            subtype_xmlid="mail.mt_note",
            author_id=self.env.ref("base.partner_root").id,
        )

    def _action_cancel(self):
        result = super()._action_cancel()
        for order in self:
            words = order._pan_sign_for_sender().env
            order._pan_sign_cancel_open(
                words._("%(record)s was cancelled.", record=order.display_name)
            )
        return result
