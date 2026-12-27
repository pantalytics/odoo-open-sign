# Sign against Odoo Enterprise 19

Every feature the public Odoo 19 documentation describes for the Enterprise app Sign
(odoo.com/documentation/19.0, Productivity, Sign, and odoo.com/app/sign-features; read
December 2026), against what this repository does. We build from that documentation,
never from Enterprise's code.

- **there**: does what the documentation describes
- **partly**: does the main thing, the last column says what is missing
- **not doing**: a choice, with the reason

## Documents and templates

| Enterprise | Status | Remark |
|---|---|---|
| Send one PDF once, without a template | there | |
| Templates with tags, authorised users and groups, valid for, message, model, redirect link | there | The redirect is a Continue button |
| Envelope: several documents, signed at once | there | One PDF with one hash; each document can be downloaded on its own |
| Favourite templates, counters of open and signed | there | |
| Signed files in a folder of Documents with tags | partly | `pan_documents_sign` in Open Documents: the signed copy goes back to the folder the file came from. No folder per template: the signed PDF is on its record |
| Send from any record's cog menu | there | |
| Public link to a template, with a last day | there | The visitor gets a personal link by mail first, so the address is proven |
| Several copies of one document | there | By that link, or sent to many at once |

## Fields

| Enterprise | Status | Remark |
|---|---|---|
| Signature, initials, text, multiline, checkbox, radio, selection, strikethrough, stamp | there | And a date the server writes |
| Placeholder, tip, mandatory, read only, alignment, size | there | |
| Filled in from the signer or the record | there | Only what the sender may read |
| Place, copy, resize, delete several | there | |
| Create your own field types | there | |

## Sending

| Enterprise | Status | Remark |
|---|---|---|
| Several signers, roles, signing order | there | |
| Send now, sign now, schedule | there | |
| Valid until, reminders | there | |
| Copy to (CC), message, attachments | there | |
| Resend, change the signer or the address | there | The earlier link stops working. A signer is refused when a value about the first one was printed |
| The signer may ask somebody else | there | |
| Sign in person | there | The device stays logged in as the sender, as in Odoo |
| WhatsApp | not doing | That app is Enterprise only |

## Signing

| Enterprise | Status | Remark |
|---|---|---|
| Draw, type or load a signature; sign all | there | |
| Signature kept for a user who is logged in | there | Never offered in person, nor by the link alone |
| Frame with a hash around the signature | there | |
| Decline with a reason | there | |
| Terms and conditions in the mail | there | |

## What it proves

| Enterprise | Status | Remark |
|---|---|---|
| Certificate of completion, activity log | there | A page at the end of the PDF |
| Code by SMS | there | `pan_sign_sms`. When the text cannot be sent the signer waits; the check is never skipped |
| Digital certificate on the document | there | `pan_sign_certificate`: the seal of the company, not of the signer |
| itsme, Aadhaar | not doing | Needs a contract with that service, and few small companies have one. The seam is `pan.sign.auth` |

## With other apps

| Enterprise | Status | Remark |
|---|---|---|
| Sales: sign a quotation | there | `pan_sign_sale`, and it says so when the quotation changed since |
| Recruitment, Employees | there | From the record's menu |
| Documents | there | In Open Documents |

## Data that comes from an Enterprise database

For who fills these apps from another database:

| Enterprise's type of field | `sign.oca.field.field_type` |
|---|---|
| signature | `signature` |
| initial | `pan_initial` |
| text | `text` |
| textarea | `pan_textarea` |
| checkbox | `check` |
| radio | `pan_radio`: a line per button, together by `pan_group`, two or more, one role |
| selection | `pan_selection`, choices in `pan_options`, one on a line |
| strikethrough | `pan_strikethrough` |
| stamp | `pan_stamp` |

- **Template line** (`sign.oca.template.item`): `pan_read_only`, `pan_align`,
  `pan_options`, `pan_group`. **Field**: `pan_placeholder`, `pan_tip`, `pan_link` with
  `pan_model_id` and `pan_path`. **Role**: `pan_extra_auth`.
- **Template**: `pan_may_replace`, `pan_redirect_url`, `pan_favorite_user_ids`,
  `pan_document_ids` (more than one file, joined in one PDF).
- **Request**: `pan_cc_ids`, `pan_attachment_ids`, `pan_scheduled_on`,
  `pan_may_replace`, `pan_redirect_url`, `pan_in_person`.
- **What was signed elsewhere** comes in as finished PDFs on their record, not as signed
  requests: our audit trail says what this Odoo saw. Evidence (`signed_on`, hashes, the
  log) is written by signing only, and a default for it is ignored.
- `pan_sign_certificate` and `pan_sign_sms` are not installed by an update of
  `pan_sign`: install them with `-i` when wanted.

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
