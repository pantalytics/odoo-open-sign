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
_HYPHEN = r"(?:-2D|%(?:25){0,8}2D|&#45;|=2D|-)"
# Every repeat has a maximum: anyone can mail us a file, and without one the search
# starts over at each word and takes hours on a file made for it.
_BREAK = r"(?:\s|=\r?\n|>|&gt;|<[^<>]{0,300}>|\u200b|\u00ad){0,32}"
# Above this many characters only links that are not broken off are looked for.
MAX_BROKEN = 1_000_000
# How deep to open a mail that is attached to a mail; below that it is read as text.
MAX_NESTED = 4
REMOVED = "removed"


def _patterns(join):
    token = r"([0-9a-f]{8})" + "".join(
        rf"{join}([0-9a-f]{{{n}}})" for n in (4, 4, 4, 12)
    )
    link = (
        r"/(?:sign_oca/(?:document|content|info|sign)|pan_sign/(?:signed|refuse))"
        rf"/(\d{{1,20}})/{token}"
    )
    return re.compile(token, re.IGNORECASE), re.compile(link, re.IGNORECASE)


BROKEN = _patterns(f"{_BREAK}{_HYPHEN}{_BREAK}")
WHOLE = _patterns(_HYPHEN)


def _token(groups):
    return "-".join(groups).lower()


def without_links(env, text):
    """The text with every signing link in it replaced by one that asks for a login."""
    if not text:
        return text
    token_re, link_re = BROKEN if len(text) <= MAX_BROKEN else WHOLE
    found = {_token(m.groups()) for m in token_re.finditer(text)}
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

    clean = token_re.sub(token, link_re.sub(link, str(text)))
    return Markup(clean) if isinstance(text, Markup) else clean


def is_text(content):
    """Whether a file can be read, and changed, as text. A PDF or an image cannot."""
    return b"\0" not in content and not content.startswith(b"%PDF")


def _clean_bytes(env, content):
    # One character per byte, so whatever is not a link comes back as it was.
    return without_links(env, content.decode("latin-1")).encode("latin-1")


def clean_mail(env, mail, nested=MAX_NESTED):
    """Take the links out of every part of a mail, whatever its encoding. In place."""
    for part in mail.walk():
        if part.is_multipart():
            continue
        content = part.get_payload(decode=True) or b""
        clean = clean_file(env, part.get_filename(), content, nested)
        if clean != content:
            part.set_payload(clean)
            del part["Content-Transfer-Encoding"]
            email.encoders.encode_base64(part)
    return mail


def clean_file(env, name, content, nested=MAX_NESTED):
    """The content of an attachment of an incoming mail, without signing links."""
    if isinstance(content, EmailMessage):
        return clean_mail(env, content, nested)
    if isinstance(content, str):
        content = content.encode("utf-8", "surrogateescape")
    if not is_text(content):
        return content
    if nested and (name or "").lower().endswith(".eml"):
        try:
            content = _clean_eml(env, content, nested - 1)
        except RecursionError:
            # Thousands of parts in one another is no mail: it is read as text.
            pass
    return _clean_bytes(env, content)


def _clean_eml(env, content, nested):
    mail = email.message_from_bytes(content, policy=email.policy.SMTP)
    before = [p.get_payload() for p in mail.walk() if not p.is_multipart()]
    clean_mail(env, mail, nested)
    after = [p.get_payload() for p in mail.walk() if not p.is_multipart()]
    return content if before == after else mail.as_bytes()
