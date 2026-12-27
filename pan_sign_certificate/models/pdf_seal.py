"""A signature of a certificate over a whole PDF: PAdES baseline B-B (ETSI EN 319 142-1).

Odoo has odoo/tools/pdf/signature.py. It takes its certificate from one field of the
company, knows RSA only, leaves out the certificates in between, does not say which
certificate signed inside the signature, and replaces the form fields of a document. So
this is our own: the file as it is, with an update after it (ISO 32000-1, 7.5.6).
"""

import hashlib
import re
from datetime import timezone
from io import BytesIO

from asn1crypto import algos, cms, core, tsp
from asn1crypto import x509 as asn1_x509

from odoo.tools.pdf import (
    ArrayObject,
    DictionaryObject,
    NameObject,
    NumberObject,
    PdfReader,
    create_string_object,
    generic,
    merge_pdf,
)

FIELD_NAME = "Company Seal"
# Print, and locked: a reader does not move or delete it.
FLAGS = 132
NUMBER = 10


class Raw(generic.NullObject):
    """Bytes that are written as they are, with a place that is filled in later."""

    def __init__(self, content):
        self.content = content

    def write_to_stream(self, stream, *_args, **_kwargs):
        stream.write(self.content)


def _written(node):
    out = BytesIO()
    try:
        node.write_to_stream(out, None)
    except TypeError:
        # Newer versions of the library have no encryption key here.
        node.write_to_stream(out)
    return out.getvalue()


def _copy(node):
    new = DictionaryObject()
    for key in node:
        new[NameObject(key)] = node.raw_get(key)
    return new


def _last_table(pdf):
    """Where the last cross reference table starts, or None when there is a stream."""
    found = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", pdf[-1024:])
    place = int(found[1]) if found else -1
    return place if 0 <= place and pdf[place : place + 4] == b"xref" else None


def cms_of(digest, certificate, chain, key_algorithm, sign):
    """The detached signature. ``certificate`` and ``chain`` are DER, ``sign`` gets the
    bytes to sign and gives the signature back."""
    leaf = asn1_x509.Certificate.load(certificate)
    sha256 = {"algorithm": "sha256"}
    algorithm = {"rsa": "sha256_rsa", "ec": "sha256_ecdsa"}[key_algorithm]
    # Which certificate signed is part of what is signed. PAdES leaves out the time
    # here: it is in the dictionary of the PDF, as the clock of this server.
    attributes = cms.CMSAttributes(
        [
            cms.CMSAttribute({"type": "content_type", "values": ["data"]}),
            cms.CMSAttribute({"type": "message_digest", "values": [digest]}),
            cms.CMSAttribute(
                {
                    "type": "signing_certificate_v2",
                    "values": [
                        tsp.SigningCertificateV2(
                            {
                                "certs": [
                                    tsp.ESSCertIDv2(
                                        {
                                            "cert_hash": hashlib.sha256(
                                                certificate
                                            ).digest()
                                        }
                                    )
                                ]
                            }
                        )
                    ],
                }
            ),
        ]
    )
    signer = cms.SignerInfo(
        {
            "version": "v1",
            "sid": cms.SignerIdentifier(
                {
                    "issuer_and_serial_number": cms.IssuerAndSerialNumber(
                        {"issuer": leaf.issuer, "serial_number": leaf.serial_number}
                    )
                }
            ),
            "digest_algorithm": algos.DigestAlgorithm(sha256),
            "signed_attrs": attributes,
            "signature_algorithm": algos.SignedDigestAlgorithm(
                {"algorithm": algorithm}
            ),
            "signature": core.OctetString(sign(attributes.dump())),
        }
    )
    return cms.ContentInfo(
        {
            "content_type": "signed_data",
            "content": cms.SignedData(
                {
                    "version": "v1",
                    "digest_algorithms": [algos.DigestAlgorithm(sha256)],
                    "encap_content_info": {"content_type": "data"},
                    "certificates": [
                        leaf,
                        *(asn1_x509.Certificate.load(der) for der in chain),
                    ],
                    "signer_infos": [signer],
                }
            ),
        }
    ).dump()


def seal(pdf, certificate, chain, key_algorithm, sign, when, name, page=1, rect=None):
    """The PDF with a seal over every byte of it.

    ``page`` and ``rect`` say where a reader can click it: over a line that is on the
    page already. Without ``rect`` it is not visible on the page."""
    table = _last_table(pdf)
    if table is None:
        pdf = merge_pdf([pdf])
        table = _last_table(pdf)
    reader = PdfReader(BytesIO(pdf), strict=False)
    trailer = reader.trailer
    if table is None or "/Encrypt" in trailer:
        raise ValueError("This PDF cannot be sealed")
    size = int(trailer["/Size"])
    field_ref = generic.IndirectObject(size, 0, reader)
    value_ref = generic.IndirectObject(size + 1, 0, reader)
    look_ref = generic.IndirectObject(size + 2, 0, reader)

    root_ref = trailer.raw_get("/Root")
    root = _copy(root_ref.get_object())
    form = _copy(root["/AcroForm"].get_object()) if "/AcroForm" in root else None
    form = form or DictionaryObject()
    form[NameObject("/Fields")] = ArrayObject(
        [*(form["/Fields"].get_object() if "/Fields" in form else []), field_ref]
    )
    # There is a signature, and a change goes after it, not over it.
    form[NameObject("/SigFlags")] = NumberObject(3)
    root[NameObject("/AcroForm")] = form

    leaf = reader.pages[page - 1]
    names = ("indirect_reference", "indirect_ref", "indirectRef")
    page_ref = next(getattr(leaf, n) for n in names if hasattr(leaf, n))
    leaf = _copy(leaf)
    leaf[NameObject("/Annots")] = ArrayObject(
        [*(leaf["/Annots"].get_object() if "/Annots" in leaf else []), field_ref]
    )

    left, bottom, right, top = rect or (0, 0, 0, 0)
    field = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Widget"),
            NameObject("/FT"): NameObject("/Sig"),
            NameObject("/T"): create_string_object(FIELD_NAME),
            NameObject("/F"): NumberObject(FLAGS),
            NameObject("/P"): page_ref,
            NameObject("/Rect"): ArrayObject(
                generic.FloatObject(round(float(v), 2))
                for v in (left, bottom, right, top)
            ),
            NameObject("/V"): value_ref,
            NameObject("/AP"): DictionaryObject({NameObject("/N"): look_ref}),
        }
    )
    # The line itself is on the page: what a reader draws over it is empty.
    look = (
        b"<< /Type /XObject /Subtype /Form /BBox [0 0 %.2f %.2f] /Resources << >> "
        b"/Length 0 >>\nstream\n\nendstream" % (right - left, top - bottom)
    )
    # A signature, and the certificates next to it with room for what is around them.
    room = len(certificate) + sum(map(len, chain)) + 4096
    hole = b"<" + b"0" * (room * 2) + b">"
    ranges = b"[0 " + b" ".join([b"9" * NUMBER] * 3) + b"]"
    value = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Sig"),
            NameObject("/Filter"): NameObject("/Adobe.PPKLite"),
            NameObject("/SubFilter"): NameObject("/ETSI.CAdES.detached"),
            NameObject("/Name"): create_string_object(name),
            NameObject("/M"): create_string_object(
                when.replace(tzinfo=timezone.utc).strftime("D:%Y%m%d%H%M%S+00'00'")
            ),
            NameObject("/ByteRange"): Raw(ranges),
            NameObject("/Contents"): Raw(hole),
        }
    )

    out = bytearray(pdf if pdf.endswith(b"\n") else pdf + b"\n")
    places = {}
    for ref, body in (
        (root_ref, _written(root)),
        (page_ref, _written(leaf)),
        (field_ref, _written(field)),
        (value_ref, _written(value)),
        (look_ref, look),
    ):
        places[ref.idnum] = (len(out), ref.generation)
        out += b"%d %d obj\n" % (ref.idnum, ref.generation)
        if ref is value_ref:
            value_at = len(out)
        out += body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 1\n0000000000 65535 f \n"
    for number, (place, generation) in sorted(places.items()):
        out += b"%d 1\n%010d %05d n \n" % (number, place, generation)
    end = DictionaryObject()
    for key in ("/Info", "/ID"):
        if key in trailer:
            end[NameObject(key)] = trailer.raw_get(key)
    end[NameObject("/Root")] = root_ref
    end[NameObject("/Size")] = NumberObject(size + 3)
    end[NameObject("/Prev")] = NumberObject(table)
    out += b"trailer\n" + _written(end) + b"\nstartxref\n%d\n%%%%EOF\n" % start

    # Everything but the signature itself.
    first = out.index(hole, value_at)
    second = first + len(hole)
    numbers = b"[0 %d %d %d]" % (first, second, len(out) - second)
    ranges_at = out.index(ranges, value_at)
    out[ranges_at : ranges_at + len(ranges)] = numbers.ljust(len(ranges))
    digest = hashlib.sha256(out[:first])
    digest.update(out[second:])
    signature = cms_of(digest.digest(), certificate, chain, key_algorithm, sign).hex()
    if len(signature) > room * 2:
        raise ValueError("The signature is larger than expected")
    out[first + 1 : first + 1 + len(signature)] = signature.encode()
    return bytes(out)
