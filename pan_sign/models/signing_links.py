"""A signing link belongs in the mail to its signer, and nowhere else in Odoo.

People answer a mail with that mail under it, and mail programs rewrite the links in
it. So this looks for the token itself, however it was written or broken off, and
checks it against the tokens that exist: other links stay as they are.
"""

import email
import email.encoders
import email.policy
import re
from email.message import EmailMessage

from markupsafe import Markup

# How a hyphen of a token can look in a mail, and what can stand around it.
_HYPHEN = r"(?:-2D|%(?:25)*2D|&#45;|=2D|-)"
_BREAK = r"(?:\s|=\r?\n|>|&gt;|<[^<>]{0,300}>|\u200b|\u00ad)*"
_JOIN = f"{_BREAK}{_HYPHEN}{_BREAK}"
_TOKEN = r"([0-9a-f]{8})" + "".join(rf"{_JOIN}([0-9a-f]{{{n}}})" for n in (4, 4, 4, 12))
TOKEN = re.compile(_TOKEN, re.IGNORECASE)
LINK = re.compile(
    r"/(?:sign_oca/(?:document|content|info|sign)|pan_sign/(?:signed|refuse))/(\d+)/"
    + _TOKEN,
    re.IGNORECASE,
)
REMOVED = "removed"


def _token(groups):
    return "-".join(groups).lower()


def without_links(env, text):
    """The text with every signing link in it replaced by one that asks for a login."""
    if not text:
        return text
    found = {_token(m.groups()) for m in TOKEN.finditer(text)}
    if not found:
        return text
    env["sign.oca.request.signer"].flush_model(["access_token"])
    env.cr.execute(
        "SELECT access_token FROM sign_oca_request_signer WHERE access_token IN %s",
        (tuple(found),),
    )
    known = {token for (token,) in env.cr.fetchall()}
    if not known:
        return text

    def link(match):
        signer, *token = match.groups()
        return f"/pan_sign/open/{signer}" if _token(token) in known else match[0]

    def token(match):
        return REMOVED if _token(match.groups()) in known else match[0]

    clean = TOKEN.sub(token, LINK.sub(link, str(text)))
    return Markup(clean) if isinstance(text, Markup) else clean


def is_text(content):
    """Whether a file can be read, and changed, as text. A PDF or an image cannot."""
    return b"\0" not in content and not content.startswith(b"%PDF")


def _clean_bytes(env, content):
    # One character per byte, so whatever is not a link comes back as it was.
    return without_links(env, content.decode("latin-1")).encode("latin-1")


def clean_mail(env, mail):
    """Take the links out of every part of a mail, whatever its encoding. In place."""
    for part in mail.walk():
        if part.is_multipart():
            continue
        content = part.get_payload(decode=True) or b""
        clean = clean_file(env, part.get_filename(), content)
        if clean != content:
            part.set_payload(clean)
            del part["Content-Transfer-Encoding"]
            email.encoders.encode_base64(part)
    return mail


def clean_file(env, name, content):
    """The content of an attachment of an incoming mail, without signing links."""
    if isinstance(content, EmailMessage):
        return clean_mail(env, content)
    if isinstance(content, str):
        content = content.encode("utf-8", "surrogateescape")
    if not is_text(content):
        return content
    if (name or "").lower().endswith(".eml"):
        mail = email.message_from_bytes(content, policy=email.policy.SMTP)
        before = [p.get_payload() for p in mail.walk() if not p.is_multipart()]
        clean_mail(env, mail)
        if before != [p.get_payload() for p in mail.walk() if not p.is_multipart()]:
            content = mail.as_bytes()
    return _clean_bytes(env, content)
