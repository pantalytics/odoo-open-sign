import re
import zlib
from datetime import datetime
from io import BytesIO

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding
from cryptography.hazmat.primitives.serialization import Encoding

from odoo.addons.pan_sign.tests.common import sample_pdf
from odoo.tests import BaseCase
from odoo.tools.pdf import PdfReader, merge_pdf

from ..models import pdf_seal
from .common import certificate, check


def seal(pdf, pair, chain=(), **values):
    built, key = pair
    is_ec = isinstance(key, ec.EllipticCurvePrivateKey)

    def sign(data):
        if is_ec:
            return key.sign(data, ec.ECDSA(hashes.SHA256()))
        return key.sign(data, padding.PKCS1v15(), hashes.SHA256())

    return pdf_seal.seal(
        pdf,
        built.public_bytes(Encoding.DER),
        [c.public_bytes(Encoding.DER) for c in chain],
        "ec" if is_ec else "rsa",
        sign,
        datetime(2026, 1, 2, 3, 4, 5),
        "Acme (BV) \\ Łódź",
        **values,
    )


def with_form():
    """A PDF with a form field that is filled in."""
    parts = [
        b"<< /Type /Catalog /Pages 2 0 R /AcroForm << /Fields [4 0 R] >> >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 300] /Annots [4 0 R] >>",
        b"<< /Type /Annot /Subtype /Widget /FT /Tx /T (Colour) /V (Blue) "
        b"/Rect [10 10 90 30] /P 3 0 R >>",
    ]
    out = b"%PDF-1.7\n"
    places = []
    for number, part in enumerate(parts, 1):
        places.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, part)
    return out, places


def with_table():
    out, places = with_form()
    start = len(out)
    out += b"xref\n0 5\n0000000000 65535 f \n"
    out += b"".join(b"%010d 00000 n \n" % place for place in places)
    return out + b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % start


def with_stream():
    """The same file as most programs write it now: no table but a stream."""
    out, places = with_form()
    start = len(out)
    rows = b"\0\0\0\xff" + b"".join(
        b"\1" + place.to_bytes(2, "big") + b"\0" for place in [*places, start]
    )
    packed = zlib.compress(rows)
    out += (
        b"5 0 obj\n<< /Type /XRef /Size 6 /W [1 2 1] /Root 1 0 R /Filter /FlateDecode "
        b"/Length %d >>\nstream\n%s\nendstream\nendobj\n" % (len(packed), packed)
    )
    return out + b"startxref\n%d\n%%%%EOF\n" % start


class TestPdfSeal(BaseCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.pair = certificate()

    def test_a_seal_that_others_can_check(self):
        pdf = seal(merge_pdf([sample_pdf()]), self.pair)
        [own] = check(pdf)
        self.assertEqual(own, self.pair[0])

    def test_any_changed_byte_breaks_it(self):
        pdf = seal(with_table(), self.pair)
        check(pdf)
        first, second = map(
            int, re.search(rb"/ByteRange \[0 (\d+) (\d+)", pdf).groups()
        )
        ranges = pdf.index(b"/ByteRange")
        broken = 0
        for place in [*range(0, first, 7), *range(second, len(pdf), 7)]:
            if ranges <= place < ranges + 60:
                continue
            other = bytearray(pdf)
            other[place] ^= 1
            with self.assertRaises(Exception, msg=place):
                check(bytes(other))
            broken += 1
        self.assertGreater(broken, 100)
        # Something behind it, such as another version of the document.
        with self.assertRaises(AssertionError):
            check(pdf + b"%")

    def test_the_file_itself_stays_as_it_was(self):
        for pdf in (with_table(), merge_pdf([sample_pdf()])):
            self.assertTrue(seal(pdf, self.pair).startswith(pdf))

    def test_fields_of_the_document_stay(self):
        for pdf in (with_table(), with_stream()):
            sealed = seal(pdf, self.pair)
            check(sealed)
            root = PdfReader(BytesIO(sealed)).trailer["/Root"]
            names = [f.get_object()["/T"] for f in root["/AcroForm"]["/Fields"]]
            self.assertEqual(names[-1], pdf_seal.FIELD_NAME)
            page = PdfReader(BytesIO(sealed)).pages[0]
            self.assertEqual(len(page["/Annots"]), 2)

    def test_an_elliptic_curve_and_a_chain(self):
        root = certificate("Root")
        middle = certificate("Middle", issuer=root)
        leaf = certificate(key=ec.generate_private_key(ec.SECP256R1()), issuer=middle)
        found = check(seal(with_table(), leaf, [middle[0], root[0]]))
        self.assertEqual(
            {c.serial_number for c in found},
            {c[0].serial_number for c in (leaf, middle, root)},
        )

    def test_who_and_when(self):
        pdf = seal(with_table(), self.pair)
        field = PdfReader(BytesIO(pdf)).trailer["/Root"]["/AcroForm"]["/Fields"][-1]
        value = field.get_object()["/V"].get_object()
        self.assertEqual(value["/Name"], "Acme (BV) \\ Łódź")
        self.assertEqual(value["/M"], "D:20260102030405+00'00'")
        self.assertEqual(value["/SubFilter"], "/ETSI.CAdES.detached")
