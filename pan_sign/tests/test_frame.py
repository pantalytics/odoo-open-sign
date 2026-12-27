import base64
from io import BytesIO

from odoo.tests import HttpCase, tagged
from odoo.tools.pdf import PdfReader

from ..models import pdf_pages
from .common import SignerCase

WORDS = "Signed with Sign Pro"


@tagged("post_install", "-at_install")
class TestFrame(SignerCase, HttpCase):
    def signed(self):
        request = self.send(self.signer_a | self.signer_b)
        self.env.flush_all()
        for signer in request.signer_ids:
            self.sign(signer)
        self.env.invalidate_all()
        self.assertEqual(request.state, "2_signed")
        pdf = PdfReader(BytesIO(base64.b64decode(request.pan_signed_pdf)))
        return request, [page.extract_text() for page in pdf.pages]

    def test_off_unless_asked(self):
        self.assertFalse(self.env.company.pan_signature_frame)
        _request, pages = self.signed()
        self.assertNotIn(WORDS, " ".join(pages))

    def test_each_signature_has_its_hash(self):
        self.env.company.pan_signature_frame = True
        request, pages = self.signed()
        self.assertEqual(pages[-2].count(WORDS), 2)
        trail = "".join(pages[-1].split())
        for signer in request.signer_ids:
            self.assertTrue(signer.inalterable_hash)
            self.assertIn(signer.inalterable_hash[:16].upper(), pages[-2])
            self.assertIn(signer.inalterable_hash, trail)
        self.assertIn("beforetheframes", trail)

    def test_the_kept_document_has_no_frame(self):
        """The hashes say what was signed: it stays what every signer saw."""
        self.env.company.pan_signature_frame = True
        request, _pages = self.signed()
        kept = base64.b64decode(request.data)
        self.assertEqual(request.pan_signed_hash, pdf_pages.sha256(kept))
        text = " ".join(p.extract_text() for p in PdfReader(BytesIO(kept)).pages)
        self.assertNotIn(WORDS, text)

    def test_the_hash_is_in_the_trail_without_frames(self):
        request, pages = self.signed()
        for signer in request.signer_ids:
            self.assertIn(signer.inalterable_hash, "".join(pages[-1].split()))
