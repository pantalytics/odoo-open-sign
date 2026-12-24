import base64
from contextlib import contextmanager
from io import BytesIO
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools.pdf import (
    ArrayObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    PdfFileReader,
    PdfFileWriter,
    PdfReader,
    createStringObject,
    generic,
)

from .. import hooks
from ..hooks import remember_what_was_kept
from ..models import pdf_pages
from .common import PanSignCase, SignerCase, sample_pdf, signature_png

LEFT, BOTTOM, RIGHT, TOP = 50, 30, 350, 630
# From a point on the paper to the place where the reader sees it, from the top left.
SEEN = {
    0: lambda x, y: (x - LEFT, TOP - y),
    90: lambda x, y: (y - BOTTOM, x - LEFT),
    180: lambda x, y: (RIGHT - x, y - BOTTOM),
    270: lambda x, y: (TOP - y, RIGHT - x),
}


def odd_page(turn):
    """A page that does not start at zero, is cropped, and is shown turned."""
    page = PdfFileReader(BytesIO(sample_pdf())).pages[0]

    def box(*edges):
        return ArrayObject([NumberObject(v) for v in edges])

    page[NameObject("/MediaBox")] = box(-20, -10, 500, 800)
    page[NameObject("/CropBox")] = box(LEFT, BOTTOM, RIGHT, TOP)
    page[NameObject("/Rotate")] = NumberObject(turn)
    writer = PdfFileWriter()
    writer.addPage(page)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


@tagged("post_install", "-at_install")
class TestPages(SignerCase, HttpCase):
    def test_a_field_is_drawn_where_the_signer_saw_it(self):
        for turn, seen in SEEN.items():
            with self.subTest(turn=turn):
                type(self).pdf_attachment = self.env["ir.attachment"].create(
                    {
                        "name": "turned.pdf",
                        "raw": odd_page(turn),
                        "mimetype": "application/pdf",
                        "res_model": "res.partner",
                        "res_id": self.record.id,
                    }
                )
                request = self.send(self.signer_a, placement="last_page")
                self.sign(request.signer_ids, {"text": {"value": "Marker"}})
                signed = PdfFileReader(BytesIO(base64.b64decode(request.data)))
                found = []

                def visit(operator, _operands, cm, tm):
                    if operator in (b"Tj", b"TJ"):
                        x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
                        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
                        found.append(seen(x, y))

                # The page is empty, so the first text is the name of the signer.
                signed.pages[0].extract_text(visitor_operand_before=visit)
                self.assertTrue(found, "the text is not on the page")
                wide, high = (600, 300) if turn in (90, 270) else (300, 600)
                x, y = found[0]
                self.assertAlmostEqual(x / wide * 100, 4, delta=2)
                self.assertTrue(88 < y / high * 100 < 93, y / high * 100)


@tagged("post_install", "-at_install")
class TestAltered(PanSignCase, TransactionCase):
    def test_one_other_byte_in_the_document_shows(self):
        request = self.send(self.signer_a)
        self.assertFalse(request.pan_altered)
        attachment = (
            self.env["ir.attachment"]
            .sudo()
            .search(
                [
                    ("res_model", "=", request._name),
                    ("res_id", "=", request.id),
                    ("res_field", "=", "pan_original_pdf"),
                ]
            )
        )
        other = bytearray(attachment.raw)
        other[-1] ^= 1
        # Past Odoo, the way somebody with the database does it.
        self.env.cr.execute(
            "UPDATE ir_attachment SET store_fname = NULL, db_datas = %s WHERE id = %s",
            [bytes(other), attachment.id],
        )
        self.env.invalidate_all()
        self.assertIn("Document as sent", request.pan_altered)

    def signed(self):
        request = self.send(self.signer_a)
        values = {"signature": signature_png(), "text": "Ann"}
        request.signer_ids.action_sign(
            {
                key: dict(item, value=values.get(item["field_type"]))
                for key, item in request.signatory_data.items()
            }
        )
        self.assertEqual(request.state, "2_signed")
        self.assertFalse(request.pan_altered)
        return request

    def merge(self, gone, stays):
        self.env["base.partner.merge.automatic.wizard"]._merge(
            [gone.id, stays.id], stays
        )
        self.env.invalidate_all()
        self.assertFalse(gone.exists())

    def test_a_contact_that_was_merged_is_no_alteration(self):
        request = self.signed()
        self.merge(self.signer_a, self.signer_b)
        self.assertEqual(request.signer_ids.partner_id, self.signer_b)
        self.assertFalse(request.pan_altered)

    def test_another_signer_put_in_its_place_shows(self):
        request = self.signed()
        self.env.cr.execute(
            "UPDATE sign_oca_request_signer SET partner_id = %s WHERE id = %s",
            [self.signer_b.id, request.signer_ids.id],
        )
        self.env.invalidate_all()
        self.assertTrue(request.pan_altered)

    def test_another_value_after_a_merge_shows(self):
        request = self.signed()
        self.merge(self.signer_a, self.signer_b)
        self.env.cr.execute(
            "UPDATE sign_oca_request_signer SET signed_on = signed_on - interval "
            "'1 day' WHERE id = %s",
            [request.signer_ids.id],
        )
        self.env.invalidate_all()
        self.assertTrue(request.pan_altered)

    def test_a_document_that_was_kept_and_is_gone_shows(self):
        request = self.send(self.signer_a)
        self.env.cr.execute(
            "DELETE FROM ir_attachment WHERE res_model = 'sign.oca.request' "
            "AND res_id = %s AND res_field = 'pan_original_pdf'",
            [request.id],
        )
        self.env.invalidate_all()
        self.assertTrue(request.pan_altered)

    def test_upgrade_from_before_this_was_kept(self):
        """As 19.0.1.1.0 left it: no document as sent, and a contact merged since."""
        request = self.signed()
        self.merge(self.signer_a, self.signer_b)
        self.env.cr.execute(
            "DELETE FROM ir_attachment WHERE res_model = 'sign.oca.request' "
            "AND res_id = %s AND res_field = 'pan_original_pdf'",
            [request.id],
        )
        self.env.cr.execute(
            "UPDATE sign_oca_request SET pan_original_kept = NULL WHERE id = %s",
            [request.id],
        )
        self.env.cr.execute(
            "UPDATE sign_oca_request_signer SET pan_signed_partner = NULL WHERE id = %s",
            [request.signer_ids.id],
        )
        kept = self.send(self.signer_b)
        kept.pan_original_kept = False
        self.env.invalidate_all()
        remember_what_was_kept(self.env)
        self.env.invalidate_all()
        self.assertFalse(request.pan_altered)
        self.assertTrue(kept.pan_original_kept)

    def fill_in(self, signer):
        values = {"signature": signature_png(), "text": "Ann"}
        return signer.action_sign(
            {
                key: dict(item, value=values.get(item["field_type"]))
                for key, item in signer.request_id.signatory_data.items()
            }
        )

    def replace(self, request, field="data"):
        """Another file in the place of this one, past Odoo."""
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE ir_attachment SET store_fname = NULL, db_datas = %s WHERE "
            "res_model = 'sign.oca.request' AND res_id = %s AND res_field = %s",
            [odd_page(0), request.id, field],
        )
        self.assertEqual(self.env.cr.rowcount, 1)
        self.env.invalidate_all()

    def empty(self, request, field):
        self.env.flush_all()
        self.env.cr.execute(
            f"UPDATE sign_oca_request SET {field} = NULL WHERE id = %s", [request.id]
        )
        self.env.invalidate_all()

    def assertReplaced(self, request, signer):
        self.assertIn("Document", request.pan_altered or "")
        data = request.data
        with self.assertRaisesRegex(UserError, "changed after it was sent"):
            self.fill_in(signer)
        self.assertFalse(signer.signed_on)
        self.assertEqual(request.data, data)

    def test_a_document_replaced_while_open_is_not_signed(self):
        request = self.send(self.signer_a)
        self.replace(request)
        self.assertReplaced(request, request.signer_ids)

    def test_a_document_replaced_while_half_signed_is_not_signed(self):
        request = self.send(self.signer_a | self.signer_b)
        first, second = request.signer_ids.sorted("id")
        self.fill_in(first)
        self.assertFalse(request.pan_altered)
        self.replace(request)
        self.assertReplaced(request, second)

    def test_every_signature_is_kept(self):
        request = self.send(self.signer_a | self.signer_b)
        for signer in request.signer_ids.sorted("id"):
            self.fill_in(signer)
            self.assertFalse(request.pan_altered)
        self.assertEqual(request.state, "2_signed")

    def test_an_emptied_hash_shows(self):
        request = self.signed()
        for field in ("pan_original_hash", "pan_file_hash", "pan_signed_hash"):
            with self.subTest(field=field):
                kept = request[field]
                self.assertTrue(kept)
                self.empty(request, field)
                self.assertTrue(request.pan_altered)
                request[field] = kept
                self.assertFalse(request.pan_altered)

    def test_an_emptied_hash_of_an_open_request_shows(self):
        request = self.send(self.signer_a)
        self.empty(request, "pan_data_hash")
        self.assertReplaced(request, request.signer_ids)

    def test_a_request_of_the_app_used_before_has_no_hash(self):
        """The data moved from there comes without, and can be signed."""
        request = self.send(self.signer_a)
        request.pan_imported = True
        for field in ("pan_data_hash", "pan_original_hash", "pan_original_kept"):
            self.empty(request, field)
        request.pan_original_pdf = False
        self.assertFalse(request.pan_altered)
        self.fill_in(request.signer_ids)
        self.assertEqual(request.state, "2_signed")
        self.assertFalse(request.pan_altered)

    def test_a_signed_request_that_never_had_hashes(self):
        """Signed with sign_oca alone, or in 19.0.1.0.0 without a copy kept."""
        request = self.signed()
        request.pan_signed_pdf = False
        self.empty(request, "pan_file_hash")
        self.assertFalse(request.pan_altered)
        for field in ("pan_signed_hash", "pan_completed_on"):
            self.empty(request, field)
        self.assertFalse(request.pan_altered)

    def test_upgrade_with_open_requests(self):
        fresh, half, replaced, half_replaced = (
            self.send(self.signer_a | self.signer_b) for _n in range(4)
        )
        for request in (half, half_replaced):
            self.fill_in(request.signer_ids.sorted("id")[0])
        self.replace(replaced)
        self.replace(half_replaced)
        requests = fresh | half | replaced | half_replaced
        for request in requests:
            self.empty(request, "pan_data_hash")
        hooks.remember_open_documents(self.env)
        self.env.invalidate_all()
        for request in fresh | half:
            self.assertFalse(request.pan_altered)
            self.fill_in(request.signer_ids.sorted("id")[1])
        for request in replaced | half_replaced:
            self.assertReplaced(request, request.signer_ids.sorted("id")[1])

    @contextmanager
    def one_document_at_a_time(self):
        """No two documents in memory, however many requests there are."""
        field = self.env["sign.oca.request"]._fields["data"]
        original = type(field).read
        read = []

        def counted(this, records):
            original(this, records)
            if this is field:
                read.append(len(field._get_all_cache_ids(records.env)))

        self.env.flush_all()
        self.env.invalidate_all()
        with patch.object(type(field), "read", counted):
            yield
        self.assertGreater(len(read), 2)
        self.assertEqual(max(read), 1)

    def test_the_upgrade_reads_one_document_at_a_time(self):
        requests = [self.send(self.signer_a) for _n in range(4)]
        for request in requests:
            self.empty(request, "pan_data_hash")
        with self.one_document_at_a_time():
            hooks.remember_open_documents(self.env)
        self.env.invalidate_all()
        for request in requests:
            self.assertEqual(request.pan_data_hash, request.pan_original_hash)

    def test_the_reminders_read_one_document_at_a_time(self):
        requests = self.env["sign.oca.request"]
        for _n in range(4):
            requests |= self.send(self.signer_a)
        requests.pan_last_sent = "2020-01-01"
        with self.one_document_at_a_time():
            requests._cron_pan_sign_reminders()
        self.assertEqual(requests.mapped("pan_reminder_count"), [1] * 4)

    def test_upgrade_tells_prints_from_other_documents(self):
        named = self.send(self.signer_a, name=self.record.display_name)
        other = self.send(self.signer_a, name="Terms")
        for request in named | other:
            self.empty(request, "pan_printed")
        hooks.tell_prints_apart(self.env)
        self.env.invalidate_all()
        self.assertEqual(named.pan_printed, "yes")
        self.assertEqual(other.pan_printed, "no")


def with_signature_field(filled):
    writer = PdfFileWriter()
    writer.addPage(PdfFileReader(BytesIO(sample_pdf())).pages[0])
    field = DictionaryObject(
        {
            NameObject("/FT"): NameObject("/Sig"),
            NameObject("/T"): createStringObject("Signature1"),
        }
    )
    if filled:
        field[NameObject("/V")] = DictionaryObject(
            {NameObject("/Type"): NameObject("/Sig")}
        )
    # As in most files: the type on the parent, the box on the page below it.
    kid = DictionaryObject({NameObject("/Subtype"): NameObject("/Widget")})
    field[NameObject("/Kids")] = ArrayObject([kid])
    writer._root_object[NameObject("/AcroForm")] = DictionaryObject(
        {NameObject("/Fields"): ArrayObject([field])}
    )
    return written(writer)


def written(writer):
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def with_form(make):
    """A PDF with the form that ``make(writer)`` gives back."""
    writer = PdfFileWriter()
    writer.addPage(PdfFileReader(BytesIO(sample_pdf())).pages[0])
    writer._root_object[NameObject("/AcroForm")] = make(writer)
    return written(writer)


@tagged("post_install", "-at_install")
class TestAppIsGone(SignerCase, HttpCase):
    def test_a_request_on_a_record_of_an_app_that_is_gone(self):
        request = self.send(self.signer_a)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE sign_oca_request SET record_ref = 'gone.app,1', "
            "pan_last_sent = '2020-01-01', pan_printed = NULL WHERE id = %s",
            [request.id],
        )
        self.env.invalidate_all()
        form = {"record_ref": {}, "state": {}, "signer_ids": {"fields": {"model": {}}}}
        self.assertFalse(request.web_read(form)[0]["record_ref"])
        hooks.tell_prints_apart(self.env)
        self.assertEqual(request.pan_printed, "no")
        request.pan_last_sent = "2020-01-01"
        request._cron_pan_sign_reminders()
        self.assertEqual(request.pan_reminder_count, 1)
        signer = request.signer_ids
        page = self.url_open(f"/sign_oca/document/{signer.id}/{signer.access_token}")
        self.assertEqual(page.status_code, 200)
        self.sign(signer)
        self.assertEqual(request.state, "2_signed")


@tagged("post_install", "-at_install")
class TestDigitallySigned(PanSignCase, TransactionCase):
    def upload(self, content):
        return self.send(
            self.signer_a,
            source="upload",
            upload=base64.b64encode(content),
            name="Signed before",
        )

    def test_a_document_with_a_digital_signature_is_not_sent(self):
        with self.assertRaisesRegex(UserError, "already has a digital signature"):
            self.upload(with_signature_field(True))

    def test_an_empty_signature_field_is_no_signature(self):
        self.assertEqual(self.upload(with_signature_field(False)).state, "0_sent")

    def test_a_form_with_nothing_in_it_is_no_signature(self):
        def nowhere(writer):
            return NumberObject(987654)

        def form(fields):
            return DictionaryObject({NameObject("/Fields"): fields})

        def field(kids):
            return DictionaryObject(
                {NameObject("/FT"): NameObject("/Sig"), NameObject("/Kids"): kids}
            )

        for name, make in {
            "form null": lambda w: generic.NullObject(),
            "form nowhere": nowhere,
            "fields null": lambda w: form(generic.NullObject()),
            "fields nowhere": lambda w: form(nowhere(w)),
            "field null": lambda w: form(ArrayObject([generic.NullObject()])),
            "field nowhere": lambda w: form(ArrayObject([nowhere(w)])),
            "kids null": lambda w: form(ArrayObject([field(generic.NullObject())])),
            "kids nowhere": lambda w: form(ArrayObject([field(nowhere(w))])),
        }.items():
            with self.subTest(name):
                # An object the file does not have: the writer would not write that.
                content = with_form(make).replace(b"987654", b"99 0 R")
                self.assertEqual(self.upload(content).state, "0_sent")

    def in_a_circle(self, signed):
        """Fields that are each other's kids, twice each: 2 to the depth to visit."""

        def make(writer):
            field = DictionaryObject({NameObject("/FT"): NameObject("/Sig")})
            ref = writer._add_object(field)
            kids = [ref, ref]
            if signed:
                value = DictionaryObject({NameObject("/Type"): NameObject("/Sig")})
                kids.append(DictionaryObject({NameObject("/V"): value}))
            field[NameObject("/Kids")] = ArrayObject(kids)
            return DictionaryObject({NameObject("/Fields"): ArrayObject([ref])})

        return with_form(make)

    def test_kids_in_a_circle_end(self):
        reader = PdfReader(BytesIO(self.in_a_circle(False)))
        visited = []
        original = DictionaryObject.__getitem__

        def counted(node, key):
            visited.append(node)
            return original(node, key)

        with patch.object(DictionaryObject, "__getitem__", counted):
            self.assertFalse(pdf_pages.digitally_signed(reader))
            self.assertLess(len(visited), 100)
        reader = PdfReader(BytesIO(self.in_a_circle(True)))
        self.assertTrue(pdf_pages.digitally_signed(reader))


def pdf_with(content, root="", resources="", more=()):
    """A PDF of one page, written by hand: other programs write what ours never would."""
    objects = [
        f"<< /Type /Catalog /Pages 2 0 R {root} >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        f" /Resources << {resources} >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        *more,
    ]
    out, places = "%PDF-1.7\n", []
    for number, body in enumerate(objects, 1):
        places.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n"
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    out += "".join(f"{place:010} 00000 n \n" for place in places)
    out += f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n"
    return (out + "%%EOF\n").encode()


@tagged("post_install", "-at_install")
class TestOddDocuments(PanSignCase, TransactionCase):
    """What the signer would run into, the sender hears."""

    def upload(self, content, **values):
        values = {"source": "upload", "upload": base64.b64encode(content), **values}
        return self.send(self.signer_a, **values)

    def test_a_page_that_cannot_be_written_on(self):
        odd = pdf_with("0 0 m ) >> 9 9 l S")
        with self.assertRaisesRegex(UserError, "Nothing can be written"):
            self.upload(odd, placement="last_page")
        # On a page of its own nothing has to be written on the odd one.
        self.assertEqual(self.upload(odd, placement="page").state, "0_sent")

    def test_a_layer_that_is_off_is_not_sent(self):
        def layers(off):
            return pdf_with(
                "/OC /L1 BDC 0 0 m 9 9 l S EMC",
                f"/OCProperties << /OCGs [5 0 R] /D << /OFF [{off}] >> >>",
                "/Properties << /L1 5 0 R >>",
                ["<< /Type /OCG /Name (Old prices) >>"],
            )

        with self.assertRaisesRegex(UserError, "layers that are switched off"):
            self.upload(layers("5 0 R"))
        self.assertEqual(self.upload(layers("")).state, "0_sent")

    def test_a_form_for_adobe_reader_is_not_sent(self):
        form = "/AcroForm << /Fields [] /XFA (<xdp/>) >>"
        with self.assertRaisesRegex(UserError, "Only Adobe Reader"):
            self.upload(pdf_with("0 0 m 9 9 l S", form))


@tagged("post_install", "-at_install")
class TestLongAuditTrail(TransactionCase):
    def test_every_event_is_on_the_paper(self):
        drawn = []
        original = pdf_pages.Table.drawOn

        def draw(table, can, x, y, *args):
            drawn.append((y, len(table._cellvalues)))
            return original(table, can, x, y, *args)

        address = "a.very.long.name@" + "department." * 8 + "example.com"
        event = ("2026-12-24 10:00:00 UTC", f"Reminder sent: {address}", "Ann", "::1")
        labels = {
            "signer_header": ["Signer", "Email", "Signed on", "IP", "Browser"],
            "event_header": ["When", "What", "Who", "IP"],
            "footer": "",
        }
        with patch.object(pdf_pages.Table, "drawOn", draw):
            pdf_pages.audit_trail_page(
                "Audit trail", [("Document", "Contract")], [], [event] * 70, labels
            )
        self.assertGreater(min(y for y, _rows in drawn), 0, "Below the paper")
        # The header is drawn again on each part.
        events = drawn[2:]
        self.assertEqual(sum(rows - 1 for _y, rows in events), 70)
