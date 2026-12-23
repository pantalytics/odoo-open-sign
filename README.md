# Sign Pro for Odoo

Send a quotation, contract or any other PDF for signature from the Odoo
record it belongs to. The signer gets a mail with a personal link, signs in
the browser (draw or type their signature; name and date are filled in),
and the signed PDF comes back on that record, with an audit trail page at
the end.

For Odoo 19 Community and Enterprise. Built on the OCA's
[`sign_oca`](https://github.com/OCA/sign/tree/19.0/sign_oca).

## What it does

- **Send for signature from the record.** On a quotation it is a button next
  to Send; on any other model it is one line of Python (inherit
  `pan.sign.mixin`). The wizard prints the record's report, takes a PDF
  already on the record, or takes an upload.
- **Fields placed for you.** Signature, name and date per signer, either on
  a signature page added at the end (the default) or along the bottom of the
  last page. Up to four signers, each with their own fields.
- **Mails on the record.** The invitation, reminders and the signed copy go
  out as notifications on the source record (a `mail.template` each, which
  you can edit), so they thread there and carry its reply-to. A mail module
  that sends per record, such as Mail Pro, sends them from the record's
  mailbox. The chatter gets a note that it was sent, without the link.
- **Reminders.** Every 3 days by default, at most 3 times, set per request.
  Also a Send reminder button.
- **A plain signer page.** It names the document, who asked and who is
  signing. After signing, the same link downloads the signed PDF.
- **Signed PDF with audit trail on the record.** As an attachment and in
  the chatter, and mailed to every signer.

- **Send a document without a record.** Sign > Send a document: a PDF, the
  signers, and either the standard place for the fields or your own.
- **Templates by the people who use them.** A Sign user makes templates and
  places the fields; only the responsible (or a Sign manager) changes one. A
  template can be for some people or groups only, and carries tags, a message
  and for how many days a request made from it is valid.
- **Valid until.** After that day nobody can sign, and the request is
  cancelled with a line in its log.
- **Who gets the PDF.** The signers of a request, and users who may read it.

## Not there yet

- A signer cannot refuse from the signing page; the sender cancels.
- Signers are asked all at once, not one after the other.
- No proof of identity by SMS or itsme.
- No fields to choose from a list, no radio buttons, no stamp.
- No public link that anyone can sign.
- One PDF per template and per request.
- No sending to many people at once.
- Colleagues in the same company contact as a follower see that request too
  (`sign_oca`'s own rule).

## Built on OCA `sign_oca`, and what we add

`sign_oca` (OCA/sign, branch 19.0, AGPL-3) does the core: templates, the
field editor, the signing widget in the portal, stamping the values into the
PDF, a log of who did what and a hash chain over the signatures. This
repository depends on it and adds:

| | sign_oca | Sign Pro |
|---|---|---|
| Start a request | From a template, or a list action that makes requests without signers | From the record, with report or PDF, signers and fields filled in |
| Date field | No | Yes, written by the server with the day of signing |
| Mails | `message_notify` with no record | Editable templates, posted on the source record |
| Reminders | No | Cron plus a button |
| Signed document | Stays on the request | Attachment and chatter post on the record, mailed with the audit trail |
| Audit trail | A QWeb certificate report (needs wkhtmltopdf) | A page appended to the signed PDF, drawn with reportlab |
| What the browser can change | The whole field, position included | Only the value; position, page and required stay as sent |
| User agent in the log | No | Yes |

## Legal: what kind of signature this is

This is a **simple electronic signature** in the sense of eIDAS
(Regulation (EU) No 910/2014, article 3(10)). It is not an advanced or a
qualified electronic signature: the signer is identified only by holding the
link that was mailed to their address, and there is no certificate or
qualified signature device. A simple electronic signature is admissible as
evidence in court (article 25(1)), and for most quotations, orders and
commercial agreements that is enough. For contracts the law requires to be
in writing with a qualified signature, use a qualified trust service.

The audit trail page records:

- the document name, the request number, the record it belongs to, the
  sender and the company;
- when the request was created and when the last signature completed it;
- the SHA-256 of the document as sent (with the signature page) and of the
  signed document (all pages before the audit trail);
- per signer: name, email address, signing time (UTC), IP address and
  browser user agent;
- every event in order: created, sent, viewed, reminders, signed,
  completed, each with time, person and IP.

`sign_oca` also keeps its own hash chain over the signatures
(`inalterable_hash`) so a later change to a signed request shows as altered.

The audit trail is not cryptographically sealed into the PDF (no PAdES
signature on the file). Integrity rests on the hashes above, stored in Odoo
and printed on the page.

## Layout

| Path | What it is |
|---|---|
| `pan_sign/` | The module: the send wizard, the mixin, mails, reminders, audit trail |
| `pan_sign_sale/` | Bridge that installs itself with Sales: the button and smart button on quotations |
| `tools/ci_test.sh` | Installs both modules next to OCA/sign and runs their tests, on Docker or a local Odoo source |
| `tools/ci_version_bump.sh` | Fails when a module changed and its version did not go up |
| `docs/screenshots/` | The signer page (`signer-page.png`) and the signature dialog, draw or type (`signer-signature-dialog.png`) |

## Running the tests

```bash
tools/ci_test.sh                                  # Docker: odoo:19.0 + postgres:16
ODOO_SRC=~/odoo ODOO_PYTHON=~/venv/bin/python \
  OCA_SIGN=~/oca/sign tools/ci_test.sh            # a local Odoo source
```

## Licence

LGPL-3.0 for the code in this repository. `sign_oca`, which it depends on,
is AGPL-3.0, so an Odoo running both is under the AGPL's terms as a whole.
No code from Odoo Enterprise's `sign` module is used.

## Running against a local Odoo on Python 3.13

Odoo 19 on Python 3.13 wants `pypdf==5.4.0` and no `PyPDF2` (see Odoo's
`requirements.txt`). With `PyPDF2` 3.x installed, `odoo.tools.pdf` picks it
and fails on `getNumPages`; with `pypdf` 7, sign_oca's page merge fails. The
Docker run uses the official image and has neither problem.
