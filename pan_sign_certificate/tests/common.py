import base64
import hashlib
import re
from datetime import datetime, timedelta, timezone
from io import BytesIO

from asn1crypto import cms
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID

from odoo.tools.pdf import PdfReader


def certificate(name="Acme Seal", key=None, issuer=None, days=(-10, 300), sign=True):
    """(certificate, key). ``issuer`` is such a pair, or nobody: signed by itself."""
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    who = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    above, above_key = issuer or (None, key)
    now = datetime.now(timezone.utc)
    built = (
        x509.CertificateBuilder()
        .subject_name(who)
        .issuer_name(above.subject if above else who)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now + timedelta(days=days[0]))
        .not_valid_after(now + timedelta(days=days[1]))
        .add_extension(
            x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False
        )
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(above_key.public_key()),
            critical=False,
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=sign,
                content_commitment=False,
                key_encipherment=not sign,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=issuer is None,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(above_key, hashes.SHA256())
    )
    return built, key


def p12(pair, chain=(), password="secret"):
    built, key = pair
    return base64.b64encode(
        pkcs12.serialize_key_and_certificates(
            b"seal",
            key,
            built,
            list(chain) or None,
            serialization.BestAvailableEncryption(password.encode()),
        )
    )


def check(pdf):
    """Verify the seal with nothing of ours, as a PDF reader does. Raises when it is
    not right, and returns the certificates in it."""
    field = PdfReader(BytesIO(pdf)).trailer["/Root"]["/AcroForm"]["/Fields"][-1]
    value = field.get_object()["/V"].get_object()
    start, first, second, last = map(int, value["/ByteRange"])
    assert start == 0 and second + last == len(pdf), "the seal leaves something out"
    # Only the signature itself is left out: a hex string between angle brackets.
    assert re.fullmatch(rb"<[0-9a-fA-F]+>", pdf[first:second])
    raw = bytes.fromhex(pdf[first + 1 : second - 1].decode())
    content = cms.ContentInfo.load(raw)
    signed = content["content"]
    [signer] = signed["signer_infos"]
    assert signer["digest_algorithm"]["algorithm"].native == "sha256"
    attributes = {a["type"].native: a["values"][0] for a in signer["signed_attrs"]}
    digest = hashlib.sha256(pdf[:first] + pdf[second:]).digest()
    assert attributes["message_digest"].native == digest, "the file was changed"
    certificates = [
        x509.load_der_x509_certificate(c.chosen.dump()) for c in signed["certificates"]
    ]
    serial = signer["sid"].chosen["serial_number"].native
    [own] = [c for c in certificates if c.serial_number == serial]
    [named] = attributes["signing_certificate_v2"]["certs"]
    assert named["cert_hash"].native == own.fingerprint(hashes.SHA256())
    data = signer["signed_attrs"].untag().dump()
    key, signature = own.public_key(), signer["signature"].native
    if isinstance(key, ec.EllipticCurvePublicKey):
        key.verify(signature, data, ec.ECDSA(hashes.SHA256()))
    else:
        key.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())
    return certificates
