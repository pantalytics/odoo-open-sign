# Scenarios

What people do with Sign Pro, on purpose and by accident, and what has to happen.

How it is covered: `unit` and `http` are Odoo tests (`tools/ci_test.sh`), `browser` is
`tools/e2e/run.sh` with the same id, `by hand` was done once, on 2026-12-23 or 24, and has no
script here, `✗` was not run, with the reason.

## Sending

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| B01 | Sender | Upload a PDF, pick a signer, press Send twice fast | One request, one mail, the request opens | browser |
| B02 | Sender | Two signers, Signing order on | Only the first is asked | browser |
| B03 | Sender | A file with one space | "This file is not a PDF", window stays open | browser |
| B04 | Sender | A picture called .pdf | The same | browser |
| B05 | Sender | A PDF cut in half | "damaged or has a password", window stays open | browser |
| A01 | Sender | A file of zero bytes | Refused | by hand |
| A02 | Sender | A PDF with a password, or with an owner password only | Refused, says what to do | by hand |
| A03 | Sender | A PDF already on the record | That file is sent | unit |
| A04 | Sender | Fields on the last page | No page added | unit |
| B09 | Sender | Place a field by hand and drag it | Kept where it was dropped, signs | browser |
| A05 | Sender | A field on a page the document does not have | Refused | unit |
| A06 | Sender | A field too small to fill in | Refused | unit |
| A07 | Sender | A signer without an email address | Refused, names the signer | unit |
| A08 | Sender | A signer who is an archived contact | Refused, names the signer | unit |
| A09 | Sender | The same person twice | Two links, both have to sign | http |
| A10 | Sender | HTML, Chinese, Arabic, emoji and 500 letters in the document name | Shown as text, signs, downloads | http |
| S29 | Sender | Signs as well | Gets a mail like the others | browser |
| A11 | Sender | May read the record but not post on it | Mails and PDF stay on the request | unit |
| A12 | Sender | Loses rights on the record before it is signed | The rights at sending count | unit |
| A13 | Sender | Sends from a record of another company | The request has the company of the record | unit |

## The page of the signer

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| S01 | Signer, no login | Type a signature, Sign, download | Signed PDF with audit trail, signature in place | browser |
| S02 | Signer | Draw with the mouse | The drawing is in the PDF | browser |
| S03 | Signer | A phone of 390 px, by touch | Fits the screen, draws, signs | browser |
| S04 | Signer | Opens the link again after signing | Thank you page and download | browser |
| S05 | Signer | Signs in two tabs | One signature, second tab shows it is signed | browser |
| S06 | Signer | Double click on Sign | One signature | browser |
| S07 | Signer | Offline when pressing Sign | Told; works once back, nothing to fill in again | browser |
| S08 | Signer | Signed, but the answer got lost | Sign again shows it is signed | browser |
| S09 | Signer | Back after signing | Not asked to sign again | browser |
| S10 | Signer | Refresh half way | Starts again, signs | browser |
| S11 | Signer | Fills in nothing | No Sign button | browser |
| S12 | Signer | An empty drawing; Esc in the window | Nothing filled in | browser |
| S13 | Signer | Cancelled while the page is open | Told on Sign, nothing signed | browser |
| S24 | Signer | Next past a checkbox that is not required; several signature fields | Goes to the signature, the box is not ticked; one drawing for all, each placed by a click | browser |
| S27 | Signer | A slow line, presses Sign again | One signature | browser |
| S28 | Signer | Types and presses Sign at once | The text is in the document | browser |
| S30 | Signer | Leaves the question for the location open | Signs without a location | browser |
| S32 | Signer | Turns the phone before Next, or the window changes size, and turns it back once the signature is in | One window for the signature, it stays, signs | browser |
| S33 | Signer | Reads 30 pages to the end, goes back and presses Next | One window for each signature | browser |
| S34 | Signer | Holds the phone on its side all the way; zooms in after the signature; empties the name and types another; refuses on the phone | Fits, the signature stays, Sign shows once all is filled in, told that it is refused | by hand |
| S35 | Signer | Types while the keyboard makes the page itself smaller, as some browsers inside an app do | Keeps typing | ✗ the page can be drawn again: what was typed stays, the field has to be tapped again |
| S36 | Signer | The website app is installed; the mail, the page and the browser in English or Dutch, at 1440 and 390 | Signs, downloads and refuses in the language of the mail | by hand |
| S17 | 王小明 | Signs | Types the name in letters that print | browser |
| S18 | محمد علي | Signs | The same | browser |
| S19 | Zoë Łukasz Ελένη Борис | Signs | Name printed as it is | browser |
| S20 | A name with HTML and emoji | Signs | Shown as text, no script runs | browser |
| S21 | A name of 500 letters | Signs with a shorter one | Signed | browser |
| P20 | Signer | Letters that cannot be printed | Refused, says which | unit |
| P21 | Signer | A required field left empty, sent past the page | Refused | unit |
| P22 | Signer | A signature that is empty or no image | Refused | unit, http |
| P23 | Signer | A photo of a signature, or a huge one | Made smaller, or refused | unit |
| P24 | Signer | Long text | Printed smaller, or refused | unit |
| P25 | Signer | Changes the place or the rules of a field | Ignored | unit |
| P26 | Signer in Auckland, server in UTC | Signs in the morning | The date is that of the signer | unit |
| P27 | Signer with a Chinese or Arabic language | Signs | The date is in digits | unit |
| P28 | Signer | Safari on a real iPhone | Signs | ✗ no device here |
| P29 | Signer | A screen reader | Can sign | ✗ not tried; the PDF viewer is pdf.js as sign_oca has it |

## Links

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| S14 | Anybody | A link with another token, of another signer, of a cancelled request | No page, no document | browser |
| S15 | Signer | After the last day | Says until when it could be signed | browser |
| B10 | Signer | Address changed, reminder sent | New link; the old one points to the last mail | browser |
| L01 | Signer | Still had the old page open | Told on Sign, nothing signed | http |
| L02 | Colleague with a login | Opens a forwarded link | Signs as that signer; the log names the user | http |
| L03 | Signer | Answers the mail | The link is not kept in the chatter | unit |
| L04 | Mail program | Rewrites the link, mails in mails, a file made to be slow | Taken out, in time | unit |
| L05 | Sender, administrator | Look for the link in Odoo | Not readable | unit |
| L06 | Visitor | Claims another IP address | The log has the real one | http |

## Several signers

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| S25 | Two signers | Press Sign at the same moment | Both are in the PDF | browser |
| S26 | Two signers in order | First, then second | The second is asked after the first | browser |
| O01 | Second in line | Uses the link, or the portal with a login, too early | "It is not your turn yet", no document, no download | http |
| O07 | Second in line | Has the page open from the portal when their turn comes | The same link goes on to work | http |
| O08 | Sender, second in line | The note, and the invitation in the log | Names only who was asked; no IP or browser of the one before | http |
| O02 | Second in line | Reminders | Go to whose turn it is only | unit |
| O03 | Second in line | Contact archived by then | The first can sign; the sender is told | http |
| O04 | Sender | Changes the order after sending | Refused | unit |
| O05 | Sender | A template with an order | Asked in that order | unit |
| O06 | One of two | Signs | Not complete until both have | http |
| O09 | Second of three in order | Refuses after the first signed | Closed; the third is never asked, the first reads that it was cancelled, no signed PDF to download | by hand |
| O10 | First in order | Sends the same signature three times at once | One signature, one mail to the second | by hand |
| O11 | One signs, one refuses | At the same moment | Signed or refused, never both | by hand |
| O12 | Second in order | The last day passes after the first signed; the sender then moves it | Says until when, cannot sign; signs once it is moved | by hand |
| O13 | Portal user, second in line | Opens it from My account at 1440 and 390 | "It is not your turn yet", no download | by hand |

## Refusing, reminding, expiring

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| S16 | Signer | Refuses with HTML in the reason, double click | Refused once, reason shown as text | browser |
| R01 | Signer | Refuses without the link or a closed request | Not possible | http |
| R02 | Cron | Not due, due, at the maximum | None, one, none | unit |
| R03 | Cron | Runs twice | One reminder | unit |
| R04 | Cron | One request fails | The others are reminded | unit |
| R05 | Cron | 5000 open requests | Half a second when none is due, 4 seconds for 100 mails | by hand |
| R06 | Cron | Past the last day | Cancelled, the sender is told | unit |
| R07 | Sender in Auckland | Valid until today | Until the end of that day there | unit |
| R08 | Cron | Killed half way | All of that run is undone; the next run mails everybody once | unit |
| R12 | Cron | Runs twice, with a cancelled and an expired request | Expired once, no mail for the cancelled one | by hand |
| R09 | Sender | The mail server does not answer when sending, or later when the mail queue runs; a mail bounces | The request says per signer that the mail did not arrive and why, the card says so too | unit; the first by hand on 2026-12-24 |
| R10 | Sender | Presses Send again once mail works | Only who did not get the mail is asked, the failed mail is not sent any more, it is not counted as a reminder | unit; by hand on 2026-12-24 |
| R11 | Sender | An open request from before 19.0.1.6.1 whose mail failed | The same | unit; by hand from 19.0.1.6.0 on 2026-12-24 |

## The document

| Id | What | Expected | Covered |
|---|---|---|---|
| P01-P14 | A4, A3, Letter on its side, a receipt, turned 90, 180, 270 and -90, a page that does not start at zero, cropped, and those together | Signature and text upright, where the signer saw them | browser |
| D01 | The same for turned, cropped and shifted pages at once | The same | http |
| S22 | 200 pages | Start goes to the field; signed with every page | browser |
| S23 | A PDF with form fields | Nothing to type in them; what was in them stays | browser |
| D02 | One byte of a document changed in the database, open or signed | A red line on the request; an open one cannot be signed | unit |
| D08 | The document replaced before anyone signed, or when half have signed | The same | unit |
| D09 | A kept hash emptied in the database | A red line; no red line where there never was a hash | unit |
| D10 | A PDF with a form that is empty, points nowhere or goes round in circles | No signature, so it is sent | unit |
| D03 | The document, its fields or signers changed in Odoo | Refused, for administrators too | unit |
| D04 | The log changed or deleted | Refused | unit |
| D05 | A PDF that already has a digital signature | Refused, says so. An empty signature field is fine | unit |
| D06 | The contact of a signer merged into another one after signing | No red line; another signer or value put there by hand does show | unit |
| D07 | A document as sent that was never kept, or was kept and is gone | No red line; a red line | unit |
| D11 | A page with content that cannot be read here, so nothing can be written on it | Refused when a field is on it, says what to do; sent when the signatures are on a page of their own | unit, by hand |
| D12 | A PDF with layers that are switched off, such as a drawing | Refused, says what to do: the signed PDF would show them | unit, by hand |
| D13 | A form that only Adobe Reader can show | The same: the signed PDF would say "Please wait" | unit, by hand |
| D14 | Four signers in order with long addresses, each reminded three times | Every event is in the audit trail | unit, by hand |
| D15 | A scan without text, a page of A0, a page without content, the same page twice, 120 pages of links to each other, a comment, a form value that was never drawn | Signs, and all of it is still there | by hand |
| D16 | A PDF whose first page is cut off halfway in its compressed text, signed at the bottom of the last page | The sender is told | ✗ the page of the signer stays without fields |
| D17 | One of several documents, or the PDF they are joined in, replaced through its attachment before sending, in a request or a template | Refused; replaced in the database, it cannot be sent | unit |
| D18 | A user or an administrator saves a default for a field of the evidence, the status or the log, or sends one along, and then replaces a signer, sends or signs | The signature, the status and the log have what happened, not the default | unit |
| D19 | The pages of one of several documents are not those of the PDF they are joined in | It cannot be sent; removing it and adding it again helps | unit |
| D20 | A sender takes the numbering of signatures off a signer in a draft | The signature has its hash all the same | unit |

## Templates

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| B11 | Sender | Template changed, archived and deleted after sending | The request stays as sent | browser |
| T01 | Another user | Changes somebody's template | Refused | unit |
| T02 | Another user | A template for some people only | Not seen | unit |
| T03 | Sender | Tags, message and days of the template | On the request | unit |

## Fields

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| F01 | Signer | Every type of field, on turned, cropped and shifted pages | Each sits in its field, upright | browser |
| F02 | Signer | Fills in every type, led by the button | Past every required field; Sign shows at the end | browser |
| F03 | Signer | Initials on every page | Made once, the next fields take them | browser |
| F04 | Signer | A read only and an offered value | The first stays as sent, the second can be changed | browser |
| F05 | Colleague | Signs again while logged in | Finds the last signature; with the link alone it is not there | browser |
| F06 | Sender | Places, copies, pastes, resizes and deletes several fields | Kept as shown, signs | browser |
| F07 | Sender | Links a field to something they may not read | Read only: refused; offered: left empty | unit |
| F08 | Signer | Posts an option that is not there, or two buttons of one choice | Refused | unit |
| F09 | Anyone | Changes the fields in the database after sending | Altered, nobody can sign | unit |
| F10 | Colleague who signs too | Reads the fields and the log over RPC | Not what was offered or filled in for another signer | unit |
| F11 | Administrator of the settings | Reads or replaces a stored signature through its file | Refused | unit |
| F12 | Signer | On a phone: taps beside a small box, two options close together, a double tap | The nearest box is set, a choice stays, what is typed can be read | browser |
| F13 | Colleague who signs too | Reads the hash of the fields, to try what was offered to another until it fits | Refused; Altered still shows to the sender | unit |

## More ways to send

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| E01 | Sender, signer | Three PDFs in one request | The signer jumps between them, and downloads each | browser |
| E02 | Sender | Schedules, cancels that, sends now | Filled in and fixed at the moment it leaves, with the sender's rights | browser, unit |
| E03 | Two people | Sign in person | No mail before, the log says so, no stored signature is offered | browser, unit |
| E04 | Signer | Asks somebody else | The first link is dead | browser |
| E05 | Sender | From the menu of any record | Sent, and back on that record | browser |
| E06 | Sender | One template to many contacts | A request each, all or none | browser, unit |
| E07 | Sender | A star, counters and the menu of templates | As shown | browser |
| E08 | Administrator | The settings | Kept | browser |
| E09 | Everybody | Any of these screens | No script error | browser |
| E10 | Colleague or customer with a login | Was replaced, and opens the button of the first mail | 404, also for the signed PDF | http |
| E11 | Manager | Schedules in the name of a colleague who may read more | The manager is in the log; a field gets only what both may read | unit |
| E12 | Signer | Signs with a link that was not mailed: in person, opened in Odoo, or the mail failed | The audit trail does not say it was sent to their address | unit, http |
| E13 | Second in order | Reads one of several documents over RPC before their turn | Nothing | unit |
| E14 | Anyone | Looks at a request from another time zone than the sender | Valid until is a day of the sender | unit |
| E15 | Sender | Looks at the signers of a request, on a desk and on a phone | Name, status and buttons are in view; Draft, Sent, Signed in that order | browser |
| E16 | Sender | Replaces a signer with something that is no address, or with another address for a contact that has one | Refused; the contact changes only with "Change Email of Contact" ticked | unit |
| E17 | Colleague who signs too | Follows the request, before their turn or after they were replaced | Reads what a signer reads: no filled in values and no documents before their turn, nothing once replaced | unit |
| E18 | Colleague who was replaced | Looks in the inbox | Nothing to sign there any more | unit |
| E19 | Colleague who signs | Signs before their turn, too late, or on a cancelled request, on the page or in Odoo | Is told why, and that is all | unit, http |
| E20 | Signer | Has a new address, and the mail with the new link fails | The audit trail does not say a mail arrived because the one before did | unit |

## Public link

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| L01 | Visitor | Types name and address on the page of the link | A personal link by mail; the trail says the name was not checked | http |
| L02 | Visitor | A link that was stopped, is past its day or used up | "Not in use any more" | http |
| L03 | Sender | Shares a template with a read only field from Odoo | Refused, says why | unit |
| L04 | Sender | May no longer read the template of their link, or left the company | The link is stopped | unit |
| L05 | Responsible for a template | Looks at links others made for it | Sees and stops them, does not get the link itself | unit |
| L07 | Sender | Opens Share Link and discards, or presses Create Link | No link; a link | browser, unit |

## Code by SMS

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| C01 | Signer | Right code, wrong code, five times wrong, after ten minutes | In; refused; a new code is needed | http |
| C02 | Signer | The text cannot be sent | Has to wait, the sender is told; the check is not skipped | unit |
| C03 | Sender | A signer without a mobile number | Refused at sending | unit |
| C04 | Signer | A real phone | Gets the text | ✗ costs credits |
| C05 | Sender | Replaces a signer whose code goes to another number | The log has both numbers | unit |
| C06 | Administrator | Uninstalls the app while a role asks for a code | The role and drafts ask for nothing, sending works; who was asked already, or is scheduled, cannot sign or be sent without it | unit |

## Seal and frame

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| Z01 | Anyone | Opens the sealed PDF | Sealed by the company, one byte changed shows | unit, by hand with pdfsig |
| Z02 | Company | The certificate is past its day | Signed without a seal, the trail claims none, the sender is told | unit |
| Z03 | Anyone | Downloads one document of a sealed envelope | It says it is a copy without the seal | unit |
| Z04 | Anyone | Opens it in Adobe Reader | Valid seal | ✗ no Adobe Reader here |
| Z05 | Company | The private key is replaced by one of another certificate | The settings say so; signed without a seal, the trail claims none | unit |

## Quotations

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| Q16 | Sales | Sends the quotation for signature | Quotation Sent, Send no longer loud, "Waiting for signature since" and who; a reminder does not move the day | unit |
| Q17 | Sales | Sends another PDF from the quotation | The quotation stays a quotation | unit |
| Q18 | Sales | Uses Odoo in Dutch, with Dutch, English or both kinds of signers | Everyone reads their own language; the document is in the shared one, or the company's | unit, http |
| Q19 | Sales | Upgrades with Dutch on and a mail text of their own | New Dutch, their own text stays | unit, by hand |
| Q20 | Sales, Customer | Uses sign_oca in Dutch next to an app with other Dutch for the same word | Our word, always | unit |
| Q01 | Sales | Send for signature | The quotation is printed, the customer asked | unit |
| B06 | Sales | Changes the price after sending | A warning, and the link says the quotation changed; Send again cancels the first link | browser |
| S31 | Customer | Has the page open while the price changes | Told on Sign, nothing signed | browser |
| Q10 | Sales | Changes the price after sending, then confirms | The old document can no longer be signed; the warning stays | unit |
| B13 | Sales | Changes the price after it was signed, then confirms | A note: confirmed at the new total, the signed document is of an earlier version | browser |
| Q11 | Customer | Signs, then accepts another total in the portal | The same note | http |
| Q12 | Customer | Accepts a changed quotation in the portal, then opens the old link | The old document can no longer be signed | http |
| B14 | Sales | Types a letter in the terms and takes it out again | No change, it can be signed | browser |
| Q15 | Sales | Changes a link or a picture in the terms, or strikes something out | The old document can no longer be signed | unit |
| Q13 | Sales | Confirms, or changes what is not on the quotation; merges the customer | No change, it can be signed | unit |
| Q14 | Sales | Sends a print from before a change, or a reminder for one | Refused, says so | unit |
| B07 | Sales | Cancels the quotation | The link does not sign any more | browser |
| Q02 | Sales | Deletes the quotation | The same | unit |
| Q03 | A colleague | Sends it again | The first request is cancelled too | unit |
| B08 | Customer | Signs | The signed PDF is in the chatter | browser |
| Q04 | Customer, sales | Accepts in the portal, or the order is confirmed by hand, unchanged | Reminders stop, the request stays open and can be signed | unit |
| Q05 | Customer | Switches an optional line on in the portal | The quotation says it changed; the old request can no longer be signed | http, unit |
| Q06 | Customer | Declines in the portal | The request is cancelled, by the customer in the log | http |
| Q07 | Sales | Changes the rate of a tax, an address, the reference or the delivery date | The quotation says it changed | unit |
| Q08 | Sales | Sends another document from the quotation | The request for the quotation stays open | unit |
| Q09 | Sales | Sends again and places the fields by hand | The first request is cancelled when the new one is sent | unit |

## Rights and running it

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| G01 | User without rights, other company | Looks for requests and files | Nothing | unit |
| G02 | Sign user | Changes what somebody else sent | Refused | unit |
| G03 | Signer with a login | Sees a draft | Not shown | unit |
| G04 | Anybody | Downloads by guessing a number | 404 | http |
| G05 | Administrator | Deletes a request that was sent | Refused | unit |
| U01 | Administrator | Upgrades from 19.0.1.0.0 and 19.0.1.4.1 with open, half signed and signed requests, quotations among them, and contacts merged before and after | All go on, links keep working, nothing shows as changed | by hand |
| U05 | Administrator | Upgrades with 4,000 open requests | One document in memory at a time, also for the reminders | unit, by hand |
| U06 | Anybody | A request on a record of an app that was uninstalled | Opens, reminds and signs, without the record | http |
| U02 | Administrator | Uninstalls and installs again | The log stays, sending works | by hand |
| U03 | Administrator | Deleted or changed a mail template or role, then upgrades | Stays that way | unit |
| U04 | admin and demo | Every menu of Sign and Sales, and one record in each | No error | by hand |
| U07 | Administrator | Installs or upgrades, looks at the home screen | Sign has our icon of now, also where an older one of ours was; one they chose or uploaded stays | unit |
| U08 | Administrator | Upgrades a Dutch database | The new field types, mail and scheduled action are in Dutch | unit, by hand |
| B12 | Sender | All screens above | No script errors | browser |
