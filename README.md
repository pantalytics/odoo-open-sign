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
  last page. Up to four signers, each with their own fields. They land where the
  signer saw them, also on pages that are turned, cropped or an odd size.
- **Everyone at once, or in order.** With Signing order on, each signer gets the
  mail once the one before has signed. Reminders go to whose turn it is.
- **Mails on the record.** The invitation, reminders and the signed copy go
  out as notifications on the source record (a `mail.template` each, which
  you can edit), so they thread there and carry its reply-to. A mail module
  that sends per record, such as Mail Pro, sends them from the record's
  mailbox. The chatter gets a note that it was sent, without the link. A sender
  who may read the record but not post on it can still send: the mails, the note
  and the signed PDF then stay on the request. The rights at the moment of sending
  count, also when they change before everyone has signed.
- **Reminders.** Every 3 days by default, at most 3 times, set per request.
  Also a Send reminder button. When the signer's address changed since the
  last mail, the reminder has a new link and the earlier one stops working. A
  signer who still had that page open is told so when they press Sign.
- **A mail that did not arrive.** When a mail fails or bounces, also later in the mail
  queue, the request names the signer and the reason. Send again invites only them.
- **Dutch.** All words of this app, and those of `sign_oca` on its screens. The mail and the
  page of a signer are in the language of that signer, what the sender hears in that of the
  sender. The signature page and the audit trail are in the language all signers share, or
  else in that of the company. A mail text you changed yourself stays when the Dutch comes in.
- **A plain signer page.** It names the document, who asked and who is
  signing. After signing, the same link downloads the signed PDF.
- **Refuse.** A signer who does not agree says so on that page, with a
  reason. The request closes for everyone and the sender gets a mail.
- **Signed PDF with audit trail on the record.** As an attachment and in
  the chatter, and mailed to every signer and to the sender.
- **Every kind of field.** Signature, initials, text on one or more lines, checkbox, radio
  buttons, a list to choose from, strikethrough, stamp and date. A field can take its value
  from the signer or the record, as an offer or read only. Copy, paste and resize several.
- **Several PDFs in one request**, a copy to others, attachments, a request that leaves at a
  day you choose, one template to many contacts, and signing in person on your device.
- **From any record.** Request Signature is in the menu of every record.
- **A public link** to a template, for a website or a poster. The visitor types name and
  address, and gets their own link by mail.
- **Somebody else signs.** The sender replaces a signer, or lets the signer do that.
- **A code by SMS** before signing, per signer (`pan_sign_sms`). It is never skipped: when the
  text cannot be sent, the signer waits. Uninstall `pan_sign_sms` and roles and drafts ask for no
  code any more; who was asked already still cannot sign without one.
- **The company's seal** on the signed PDF, with a certificate you upload
  (`pan_sign_certificate`), and a frame with a number around each signature.
- **Send a document without a record.** Sign > Send a document: a PDF, the
  signers, and either the standard place for the fields or your own.
- **Templates by the people who use them.** A Sign user makes templates and
  places the fields; only the responsible (or a Sign manager) changes one. A
  template can be for some people or groups only, and carries tags, a message
  and for how many days a request made from it is valid.
- **A quotation that is out.** Sending the printed quotation makes it Quotation Sent, and the
  form says "Waiting for signature since", with who has to sign. A quotation that was sent
  before 19.0.1.2.0 of `pan_sign_sale` keeps its state, and says it as well. As after
  Odoo's own Send, it has to be cancelled before it can be deleted.
- **A quotation that changes.** When the lines, prices, customer or terms change after
  sending, the quotation says so and the document that is out can no longer be signed:
  the link tells the customer to ask for a new one. That goes for filling in the customer
  reference or the delivery date after sending as well. Printing and sending it again cancels
  the earlier request, and so does cancelling the quotation. Another document
  sent from the quotation leaves its request open. Once the order is confirmed there are
  no more reminders; a request for the same quotation can still be signed. When it was
  signed at another total than it is confirmed at, a note on the order says so.
- **Valid until.** After that day nobody can sign, the request is
  cancelled with a line in its log, and the sender gets a mail.

## Who can do what

| Who | Sees | Changes |
|---|---|---|
| The signer, by the link in the mail | That document, while it can be signed and once it is signed | Signs or refuses, once |
| An internal user without Sign rights | Requests they have to sign | Nothing |
| Sign user | Requests they sent, follow or have to sign. Who signs sees no more by following | Requests they sent |
| Sign user, all documents | Every request of their companies | Every request of their companies |
| Sign administrator | The same | The same, and roles, fields and tags |

- **The link is the only way to sign.** It works with its own token, whoever
  is logged in. Only the mail to the signer has it: users, the sender and
  administrators do not read it in Odoo. A signer who works in this Odoo
  opens it from their inbox. (A system administrator can read the mail queue.)
  When somebody answers the mail, the link is taken out of their answer before
  Odoo keeps it, in the text and in attached mails and text files. In a text of
  more than a million characters, a link that is broken off over lines is not found.
- **A sent request is fixed.** Its document, fields, signers and status
  change by signing, refusing or cancelling only, not by editing a record or
  its attachment. Of several documents in one request, the files cannot be replaced
  before sending either. A request that was ever sent cannot be deleted, also
  after cancelling. The log is added to and never
  changed, by administrators either. Someone with access to the database or
  the server can change anything; the hashes below are how that shows.
- **A signer fills in values, nothing else.** Where a field sits, on which page
  and whether it is required stay as they were sent. Long text is printed
  smaller to stay in its field; what does not fit is refused, and so are
  characters the document cannot print. A photo of a signature is kept at 1200 by
  600 pixels at most.
- **What Odoo fills in for one signer is for that signer.** Colleagues who sign the
  same request read it once it is signed, in the document. The sender sees it in the log.
- **A request is scheduled by who schedules it.** Their name is in the log, also when it
  goes out in the name of a colleague, and it is filled in with what both may read.
- **A stored signature is its owner's.** An administrator of the settings does not get at
  it in Odoo either.
- **A public link stops** when its maker may no longer read the template. Whoever is
  responsible for the template sees the links others made for it, and can stop them.
- **What you are about to send is yours.** Nobody else reads or changes a send
  window that is still open, the uploaded PDF included.
- **The file on the record is a copy.** The signed PDF with its audit trail
  is kept with the request too, and that is the one the link downloads.

## Not there yet

[`docs/PARITY.md`](docs/PARITY.md) has every feature of the Enterprise app next to ours.

- No proof of identity by itsme or another service. `pan.sign.auth` is where one plugs in.
- While somebody signs in person the device stays logged in as the sender: stay with it.

- A PDF that already has a digital signature is refused: writing on it would undo that
  signature.
- A PDF with layers that are switched off, or a form that only Adobe Reader can show, is
  refused: the signed document would look different from what was signed. Print it to a new
  PDF first.
- What a signer types is printed in Latin, Greek and
  Cyrillic letters; not yet in Arabic, Hebrew, Chinese or Japanese. A signer with a
  name in those letters finds the name field empty and types it in letters that can be
  printed. The signature page has their email address, and the audit trail has the
  codes of the characters, such as `[U+738B]`.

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
| Signing order | No | Yes, per request or template |
| Reminders | No | Cron plus a button |
| Signed document | Stays on the request | Attachment and chatter post on the record, mailed with the audit trail |
| Audit trail | A QWeb certificate report (needs wkhtmltopdf) | A page appended to the signed PDF, drawn with reportlab |
| User agent in the log | No | Yes |
| Refuse to sign | No | Yes, with a reason |

## Legal: what kind of signature this is

This is a **simple electronic signature** in the sense of eIDAS
(Regulation (EU) No 910/2014, article 3(10)). It is not an advanced or a
qualified electronic signature: the signer is identified only by holding the
link that was mailed to their address (and with `pan_sign_sms` the phone), and there is
no certificate of the signer or qualified signature device. A court may not refuse a simple electronic signature as
evidence only because it is electronic (article 25(1)); how much it proves is up to
the court. In the Netherlands it counts as a handwritten one when the way of signing is
reliable enough for what it is used for (article 3:15a of the Civil Code). For most
quotations and orders that is so; when much depends on who signed, use an advanced or
qualified signature. For contracts the law requires to be
in writing with a qualified signature, use a qualified trust service.

The audit trail page records:

- the document name, the request number, the record it belongs to, the
  sender and the company;
- when the request was created and when the last signature completed it;
- the SHA-256 of the document as sent (with the signature page) and of the
  signed document before this page was added. Odoo keeps both files with the
  request;
- per signer: name, the email address the link went to, signing time (UTC),
  IP address and browser user agent, and how we know who it was: a link that was mailed,
  in person on the device of the sender, or logged in to Odoo. When no mail with the link
  went out, it does not say so;
- every event in order: created, sent, viewed, reminders, a changed last day,
  signed, completed, each with time, person and IP. A mail with a link is
  listed with the address it went to. When a link is used in a browser
  where someone else is logged in to Odoo, it names that user.

When the link was mailed, it proves that someone who had the link mailed to that address
signed at that time, from that IP address. It does not prove who was at the keyboard. The IP
address is the one Odoo sees: behind a proxy, turn on `proxy_mode`.

The request compares its files with these hashes, and the signatures with the hash chain
`sign_oca` keeps over them (`inalterable_hash`), each time it is opened. A file or a
signature that was changed outside Odoo, or a hash that is gone, shows as a red line, and
a document that was replaced while the request is open cannot be signed. Merging the
contact of a signer does not count as a change. Requests sent before 19.0.1.3.0 have the hash of the document as it was
sent, not the file. Someone who changes the
file and its hash in the database is not noticed there; the mailed copy still shows it.

With `pan_sign_certificate` and a certificate of your company, the signed PDF gets a
digital seal: a PDF reader shows that it came from your company and was not changed
since. When the seal does not verify with the certificate, such as after the key was
replaced, the document gets none and says none. It is the seal of the company, put on by the server at the server's time without a
timestamp service. It does not make the signer's signature an advanced or qualified one.
A code by SMS adds that the signer had that phone.

Without it the audit trail is not cryptographically sealed into the PDF. Integrity rests on the hashes above, printed on the
page and stored in Odoo, next to the SHA-256 of the signed copy that went out
(`Signed copy SHA-256` on the request): a copy that was changed has another
one.

## Installing, upgrading, uninstalling

- **On a database that already uses `sign_oca`.** Requests that were sent
  before keep their links and get no reminders by themselves. The first reminder
  you send has a new link, and the earlier one stops working: Odoo did not keep
  which address that one went to. Links in earlier messages in the chatter are
  taken out.
- **Upgrading.** Roles, the Date field, mail templates, the cron and the menus
  are yours after the first install: an upgrade does not change what you
  changed and does not bring back what you deleted.
  Coming from 19.0.1.0.0, the first reminder of a request that is still open has
  a new link, and the link in the earlier mail stops working.
  A quotation sent before 19.0.1.5.0 can be signed when it changed as well: what it said
  at sending was not kept.
  From 19.0.1.7.0 on there are `pan_sign_certificate` and `pan_sign_sms`. An update does
  not install a new module: do that by hand on a database that is in use.
- **Uninstalling.** Export the signed documents first (Signed PDF on each
  request). The fields of this module go with it: the signed copy kept with
  the request, the hashes and the addresses in the log. What stays: the signed
  PDF on the record, the requests, and every line of their log.

## Layout

| Path | What it is |
|---|---|
| `pan_sign/` | The module: the send wizard, the mixin, mails, reminders, audit trail |
| `pan_sign_sale/` | Bridge that installs itself with Sales: the button and smart button on quotations |
| `pan_sign_certificate/` | The seal of the company on the signed PDF |
| `pan_sign_sms/` | A code by SMS before signing |
| `docs/PARITY.md` | Every feature of the Enterprise app next to ours |
| `tools/ci_test.sh` | Installs the modules next to OCA/sign and runs their tests, on Docker or a local Odoo source |
| `tools/ci_version_bump.sh` | Fails when a module changed and its version did not go up |
| `tools/e2e/` | The signer and the sender in a real browser, and where fields land on odd pages |
| `docs/SCENARIOS.md` | What people do with it, what has to happen, and how each is covered |
| `docs/screenshots/` | The signer page (`signer-page.png`) and the signature dialog, draw or type (`signer-signature-dialog.png`) |

## Running the tests

```bash
tools/ci_test.sh                                  # Docker: odoo:19.0 + postgres:16
ODOO_SRC=~/odoo ODOO_PYTHON=~/venv/bin/python \
  OCA_SIGN=~/oca/sign tools/ci_test.sh            # a local Odoo source
```

In a browser, on a test database with both modules and `admin` / `admin` (it leaves its
contacts and requests there; needs node with playwright, and `pdftoppm`):

```bash
tools/e2e/run.sh http://127.0.0.1:8069 mydatabase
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

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
