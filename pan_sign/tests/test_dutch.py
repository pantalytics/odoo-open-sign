import base64
import re
from io import BytesIO

import polib
from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import file_path, html2plaintext
from odoo.tools.pdf import PdfFileReader
from odoo.tools.translate import TranslationModuleReader

from .. import own_texts
from ..hooks import speak_own_language
from .common import PanSignCase, SignerCase

ENGLISH = re.compile(
    r"\b(the|you|your|sign|signed|signer|document could|open the link|has been)\b", re.I
)


def speak_dutch(env, *modules):
    env["res.lang"]._activate_lang("nl_NL")
    env["ir.module.module"].search(
        [("name", "in", modules or ["mail", "portal", "pan_sign"])]
    )._update_translations(["nl_NL"])
    env.invalidate_all()


def placeholders(text):
    return sorted(re.findall(r"%\(\w+\)s|%s|\{\{.*?\}\}|t-out=\"[^\"]*\"", text))


def printed(pdf):
    pages = PdfFileReader(BytesIO(pdf)).pages
    return " ".join(" ".join(page.extractText() for page in pages).split())


class DutchCase:
    """Whether everything a module says is in its Dutch file."""

    module = "pan_sign"
    # Odoo skips the tests of a parent class unless told otherwise.
    allow_inherited_tests_method = True

    def test_every_string_of_ours_has_dutch(self):
        """A new label, error or mail without Dutch stops here. Add it to i18n/nl.po."""
        path = file_path(f"{self.module}/i18n/nl.po")
        dutch = {e.msgid: e for e in polib.pofile(path) if not e.obsolete}
        missing = set()
        for _module, _type, _name, _id, source, *_rest in TranslationModuleReader(
            self.env.cr, modules=[self.module]
        ):
            entry = dutch.get(source)
            if not entry or not entry.msgstr or entry.fuzzy:
                missing.add(source)
        self.assertFalse(missing)

    def test_odoo_reads_the_dutch_of_our_code(self):
        """It skips an entry without this comment, or that is not in the pot beside it, and
        shows the English."""
        known = polib.pofile(file_path(f"{self.module}/i18n/{self.module}.pot"))
        known = {entry.msgid for entry in known}
        dutch = polib.pofile(file_path(f"{self.module}/i18n/nl.po"))
        self.assertFalse({entry.msgid for entry in dutch} - known)
        for entry in dutch:
            for place, _line in entry.occurrences:
                if place.startswith("code:"):
                    kind = "python" if ".py" in place else "javascript"
                    self.assertIn(f"odoo-{kind}", entry.comment, entry.msgid)

    def test_dutch_keeps_the_placeholders(self):
        for entry in polib.pofile(file_path(f"{self.module}/i18n/nl.po")):
            self.assertEqual(
                placeholders(entry.msgid), placeholders(entry.msgstr), entry.msgid
            )


@tagged("post_install", "-at_install")
class TestDutchComplete(DutchCase, TransactionCase):
    def test_dutch_for_sign_oca_still_fits(self):
        """What we translate in the screens of sign_oca is still there, word for word."""
        speak_dutch(self.env)
        for entry in polib.pofile(file_path("pan_sign/i18n_extra/nl.po")):
            for place, _line in entry.occurrences:
                if not place.startswith("model_terms:"):
                    continue
                _kind, where, xml_id = place.split(":", 2)
                record = self.env.ref(xml_id, raise_if_not_found=False)
                self.assertTrue(record, f"{xml_id} is gone")
                name = where.split(",")[1]
                terms = record._fields[name].get_trans_terms(record[name])
                self.assertIn(entry.msgid, terms, xml_id)

    def test_our_mails_have_dutch_as_they_are_shipped(self):
        """2026-12-24: the Dutch file was made from a database where somebody had
        changed the invitation, so the mail we ship had none."""
        dutch = {
            e.msgid: e.msgstr for e in polib.pofile(file_path("pan_sign/i18n/nl.po"))
        }
        tree = etree.parse(file_path("pan_sign/data/mail_templates.xml"))
        for field in tree.iterfind(".//field[@name='body_html']"):
            shipped = (field.text or "") + "".join(
                etree.tostring(node, encoding="unicode") for node in field
            )
            self.assertTrue(dutch.get(shipped.lstrip("\n")), shipped[:300])


@tagged("post_install", "-at_install")
class TestDutchForTheReader(PanSignCase, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        speak_dutch(cls.env)
        cls.signer_a.write({"lang": "nl_NL", "name": "Anna Smit"})

    def mail(self, partner):
        return self.env["mail.message"].search(
            [("partner_ids", "in", partner.ids)], order="id desc", limit=1
        )

    def test_each_signer_gets_their_own_language(self):
        self.send(self.signer_a | self.signer_b)
        dutch, english = self.mail(self.signer_a), self.mail(self.signer_b)
        self.assertIn("Graag ondertekenen", dutch.subject)
        self.assertIn("Bekijken en ondertekenen", dutch.body)
        self.assertNotRegex(
            html2plaintext(dutch.body).replace("Please sign before Friday.", ""),
            ENGLISH,
        )
        self.assertIn("Please sign", english.subject)
        self.assertIn("Review and sign", english.body)

    def test_the_mail_around_it_is_in_that_language_too(self):
        self.send(self.signer_a)
        sent = self.env["mail.mail"].search(
            [("mail_message_id", "=", self.mail(self.signer_a).id)]
        )
        text = html2plaintext(sent.body_html).replace("Please sign before Friday.", "")
        self.assertNotRegex(text, ENGLISH)

    def test_the_sender_reads_their_own_language(self):
        user = new_test_user(self.env, "dutch_sender", email="dutch@example.com")
        request = self.send(self.signer_b)
        request.sudo().user_id = user
        user.lang = "nl_NL"
        request.signer_ids.sudo()._pan_refuse("Te duur")
        told = self.mail(user.partner_id)
        self.assertIn("Geweigerd", told.subject)
        self.assertIn("niet ondertekenen", told.body)

    def test_the_document_is_in_the_language_of_all_signers(self):
        request = self.send(self.signer_a, placement="page")
        self.assertIn("Handtekeningen", printed(base64.b64decode(request.data)))
        names = {item["name"] for item in request.signatory_data.values()}
        self.assertEqual(names, {"Handtekening", "Naam", "Datum"})
        trail = printed(request._pan_audit_trail_pdf())
        self.assertIn("Verloop van de ondertekening", trail)
        self.assertIn("Uitnodiging verstuurd", trail)
        self.assertIn("Gewone elektronische handtekening", trail)
        self.assertNotRegex(trail, ENGLISH)

    def test_signers_of_two_languages_read_that_of_the_company(self):
        request = self.send(self.signer_a | self.signer_b, placement="page")
        self.assertIn("Signatures", printed(base64.b64decode(request.data)))
        self.assertIn("Audit trail", printed(request._pan_audit_trail_pdf()))

    def test_a_field_somebody_named_keeps_that_name(self):
        self.env.ref("pan_sign.sign_field_date").name = "Getekend te"
        request = self.send(self.signer_b)
        names = {item["name"] for item in request.signatory_data.values()}
        self.assertEqual(names, {"Signature", "Name", "Getekend te"})

    def test_an_error_for_the_signer(self):
        request = self.send(self.signer_a)
        signer = request.signer_ids.with_context(lang="nl_NL").sudo()
        with self.assertRaisesRegex(UserError, "Handtekening is niet ingevuld"):
            signer.action_sign({})

    def test_a_mail_somebody_rewrote_stays(self):
        invite = self.env.ref("pan_sign.mail_template_sign_invite")
        reminder = self.env.ref("pan_sign.mail_template_sign_reminder")
        self.env.cr.execute(
            "UPDATE mail_template SET subject = subject - 'nl_NL', "
            "body_html = body_html - 'nl_NL' WHERE id IN %s",
            [(invite.id, reminder.id)],
        )
        self.env.invalidate_all()
        invite.with_context(lang="en_US").body_html = "<p>Our own words</p>"
        own_texts.keep(self.env)
        speak_dutch(self.env)
        dutch = invite.with_context(lang="nl_NL")
        self.assertIn("Our own words", dutch.body_html)
        self.assertIn("Graag ondertekenen", dutch.subject)
        self.assertIn("Hallo", reminder.with_context(lang="nl_NL").body_html)

    def test_roles_and_fields_speak_the_language_of_the_office(self):
        role = self.env.ref("pan_sign.sign_role_signer_1")
        customer = self.env.ref("sign_oca.sign_role_customer")
        date = self.env.ref("pan_sign.sign_field_date")
        role.name, customer.name, date.name = "Signer 1", "Customer", "Day"
        self.env["res.users"].search([("share", "=", False)]).lang = "nl_NL"
        speak_own_language(self.env)
        self.assertEqual(role.name, "Ondertekenaar 1")
        self.assertEqual(customer.name, "Klant")
        self.assertEqual(date.name, "Day")


@tagged("post_install", "-at_install")
class TestDutchPages(SignerCase, HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        speak_dutch(cls.env)
        cls.signer_a.write({"lang": "nl_NL", "name": "Anna Smit"})

    def page(self, path):
        response = self.url_open(path)
        self.assertEqual(response.status_code, 200)
        text = html2plaintext(response.text, include_references=False)
        return response.text, text

    def test_the_pages_of_a_dutch_signer(self):
        """In an English browser, and without an account: the link says who reads."""
        self.opener.headers["Accept-Language"] = "en-US"
        request = self.send(self.signer_a, name="Contract")
        signer = request.signer_ids
        link = f"{signer.id}/{signer.access_token}"
        html, text = self.page(f"/pan_sign/refuse/{link}")
        self.assertIn('lang="nl', html)
        self.assertIn("Weigeren", text)
        self.assertNotRegex(text, ENGLISH)
        self.sign(signer)
        _html, text = self.page(f"/sign_oca/document/{link}")
        self.assertIn("Je hebt getekend:", text)
        self.assertNotRegex(text, ENGLISH)

    def test_a_dutch_error_on_the_page(self):
        request = self.send(self.signer_a, name="Contract")
        signer = request.signer_ids
        response = self.url_open(
            f"/sign_oca/sign/{signer.id}/{signer.access_token}",
            data='{"jsonrpc": "2.0", "method": "call", "params": {"items": {}}}',
            headers={"Content-Type": "application/json"},
        )
        self.assertIn("is niet ingevuld", response.text)

    def test_the_scripts_of_the_page_have_dutch(self):
        response = self.url_open("/website/translations?lang=nl_NL").json()
        text = str(response)
        self.assertIn(". Je tekent als", text)

    def test_the_scripts_of_oca_say_our_words(self):
        """The web client looks in the words of the module itself, then in one list of
        all modules. That one has no fixed order: the last to come wins."""
        for path in ("/web/webclient/translations", "/website/translations"):
            answer = self.url_open(f"{path}?lang=nl_NL").json()
            words = {
                module: {m["id"]: m["string"] for m in found["messages"]}
                for module, found in answer["modules"].items()
            }
            for entry in polib.pofile(file_path("pan_sign/i18n_extra/nl.po")):
                if "odoo-javascript" not in entry.comment:
                    continue
                said = {words["sign_oca"].get(entry.msgid)} - {None} or {
                    found[entry.msgid]
                    for found in words.values()
                    if entry.msgid in found
                }
                with self.subTest(path, word=entry.msgid):
                    self.assertEqual(said, {entry.msgstr})
