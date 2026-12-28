import base64

from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from ..models import pdf_pages
from .common import SignerCase, TemplateCase, pdf_of, words


@tagged("post_install", "-at_install")
class TestDocuments(TemplateCase, TransactionCase):
    def add(self, parent, name, *texts, **values):
        field = "request_id" if parent._name == "sign.oca.request" else "template_id"
        vals = {
            field: parent.id,
            "name": name,
            "file": base64.b64encode(pdf_of(*texts)),
        }
        return parent.env["pan.sign.document"].create(dict(vals, **values))

    def content(self, record):
        return base64.b64decode(record.with_context(bin_size=False).data)

    def test_one_document_is_as_before(self):
        request = self.draft()
        request.action_send()
        self.assertFalse(request.pan_document_ids)
        self.assertFalse(self.env["pan.sign.document"].search_count([]))

    def test_documents_are_joined_and_fields_stay_on_their_page(self):
        request = self.draft()
        annex = self.add(request, "Annex.pdf", "Annex 1", "Annex 2")
        self.assertEqual(
            request.pan_document_ids.mapped(lambda d: (d.name, d.pages)),
            [("Lease", "1"), ("Annex", "2-3")],
        )
        self.assertEqual(words(self.content(request)), ["Lease", "Annex 1", "Annex 2"])
        self.assertEqual(annex.file_hash, pdf_pages.sha256(annex._pan_content()))
        annex.sequence = 0
        self.assertEqual(words(self.content(request)), ["Annex 1", "Annex 2", "Lease"])
        self.assertEqual([i["page"] for i in request.signatory_data.values()], [3])
        annex.unlink()
        self.assertEqual(words(self.content(request)), ["Lease"])
        self.assertEqual([i["page"] for i in request.signatory_data.values()], [1])

    def test_a_field_goes_with_the_document_it_is_on(self):
        request = self.draft()
        self.add(request, "Annex", "Annex")
        request.pan_document_ids.filtered(lambda d: d.name == "Lease").unlink()
        self.assertFalse(request.signatory_data)
        with self.assertRaises(UserError):
            request.pan_document_ids.unlink()

    def test_a_template_with_documents(self):
        annex = self.add(self.template, "Annex", "Annex")
        annex.sequence = 0
        self.assertEqual(self.template.item_ids.page, 2)
        copied = self.template.with_user(self.bob).copy()
        self.assertEqual(copied.pan_user_id, self.bob)
        self.assertEqual(copied.item_ids.page, 2)
        self.assertEqual(copied.pan_document_ids.mapped("name"), ["Annex", "Lease"])
        request = self.draft()
        self.assertEqual(request.pan_document_ids.mapped("name"), ["Annex", "Lease"])
        self.assertEqual(request.copy().pan_document_ids.mapped("pages"), ["1", "2"])
        annex.unlink()
        self.assertEqual(self.template.item_ids.page, 1)
        self.assertEqual(len(request.pan_document_ids), 2)

    def test_what_is_in_the_file_is_not_up_to_the_user(self):
        request = self.draft()
        annex = self.add(
            request, "Annex", "Annex", file_hash="mine", first_page=7, last_page=9
        )
        self.assertEqual((annex.first_page, annex.last_page), (2, 2))
        self.assertNotEqual(annex.file_hash, "mine")
        for vals in (
            {"file": base64.b64encode(pdf_of("Other"))},
            {"file_hash": "mine"},
            {"first_page": 1},
            {"request_id": self.draft().id},
        ):
            with self.assertRaises(UserError):
                annex.write(vals)
        with self.assertRaises(UserError):
            request.data = base64.b64encode(pdf_of("Other"))
        with self.assertRaises(UserError):
            self.add(request, "No PDF", file=base64.b64encode(b"hello"))

    def test_fixed_once_sent(self):
        request = self.draft()
        annex = self.add(request, "Annex", "Annex")
        request.action_send()
        with self.assertRaises(UserError):
            annex.sequence = 0
        with self.assertRaises(UserError):
            annex.name = "Something else"
        with self.assertRaises(UserError):
            annex.unlink()
        with self.assertRaises(UserError):
            self.add(request, "Late", "Late")
        file = self.env["ir.attachment"].search(
            [
                ("res_model", "=", "pan.sign.document"),
                ("res_id", "=", annex.id),
                ("res_field", "=", "file"),
            ]
        )
        with self.assertRaises(UserError):
            file.with_user(self.env.ref("base.user_admin")).raw = b"other"

    def files_of(self, record, field="data"):
        return self.env["ir.attachment"].search(
            [
                ("res_model", "=", record._name),
                ("res_id", "in", record.ids),
                ("res_field", "=", field),
            ]
        )

    def test_a_draft_is_not_changed_behind_its_list(self):
        """The audit trail has the hash of each: that has to be of what is signed."""
        self.add(self.template, "Annex", "Annex")
        request = self.draft()
        other = base64.b64encode(pdf_of("Other", "Other annex"))
        for record in (request, self.template):
            for file in (
                self.files_of(record),
                self.files_of(record.pan_document_ids, "file")[:1],
            ):
                self.assertTrue(file)
                for user in (self.ann, self.env.ref("base.user_admin")):
                    with self.assertRaises(UserError):
                        file.with_user(user).datas = other
            with self.assertRaises(AccessError):
                record.with_user(self.ann).pan_joined_hash = "mine"
        with self.assertRaises(AccessError):
            self.draft(pan_joined_hash="mine")
        request.action_send()
        self.assertEqual(request.state, "0_sent")

    def test_what_changed_anyway_is_not_sent(self):
        self.add(self.template, "Annex", "Annex")
        other = base64.b64encode(pdf_of("Other", "Other annex"))
        whole, part = self.draft(), self.draft()
        self.files_of(whole).sudo().datas = other
        self.files_of(part.pan_document_ids, "file")[:1].sudo().datas = other
        self.files_of(self.template).sudo().datas = other
        self.env.invalidate_all()
        for request in (whole, part, self.draft()):
            self.assertEqual(len(request.pan_document_ids), 2)
            with self.assertRaises(UserError) as caught:
                request.action_send()
            self.assertIn("The documents changed", str(caught.exception))
            self.assertEqual(request.state, "1_draft")

    def test_who_is_not_in_turn_reads_none(self):
        template = self.make_template(self.role, self.other_role)
        request = self.draft(
            self.signer_a | self.bob.partner_id, template=template, pan_in_order=True
        )
        annex = self.add(request, "Annex", "Annex")
        request.action_send()
        theirs = annex.with_user(self.bob)
        self.assertFalse(theirs.search_read([("id", "=", annex.id)], ["file"]))
        with self.assertRaises(AccessError):
            theirs.read(["file"])
        self.assertFalse(request.with_user(self.bob).pan_document_ids)
        self.sign_all(
            request.signer_ids.filtered(lambda s: s.partner_id == self.signer_a)
        )
        self.env.invalidate_all()
        self.assertTrue(theirs.search_read([("id", "=", annex.id)], ["file"]))
        self.assertTrue(theirs.read(["file"]))

    def test_a_changed_file_shows(self):
        request = self.draft()
        annex = self.add(request, "Annex", "Annex")
        request.action_send()
        self.assertFalse(request.pan_altered)
        annex.sudo().write({"file": base64.b64encode(pdf_of("Other"))})
        request.invalidate_recordset()
        self.assertEqual(request.pan_altered, "Annex")

    def test_the_audit_trail_names_each(self):
        request = self.draft()
        annex = self.add(request, "Annex", "Annex")
        request.action_send()
        self.sign_all(request.signer_ids)
        self.assertEqual(request.state, "2_signed")
        audit = " ".join(words(request._pan_download()[1])[2:])
        flat = "".join(audit.split())
        self.assertIn("Annex,pages2,SHA-256", flat)
        self.assertIn(annex.file_hash, flat)
        name, pdf = request._pan_download_document(annex)
        self.assertIn("Annex", name)
        self.assertEqual(words(pdf), ["Annex"])

    def test_who_sees_them(self):
        request = self.draft(self.bob.partner_id)
        annex = self.add(request, "Annex", "Annex")
        page = self.add(self.template, "House rules", "Rules")
        outsider = new_test_user(self.env, "make_out", "base.group_user")
        found = self.env["pan.sign.document"]
        self.assertNotIn(annex, found.with_user(self.bob).search([]))
        self.assertIn(page, found.with_user(self.bob).search([]))
        self.assertFalse(found.with_user(outsider).search([]))
        self.template.pan_user_ids = self.ann
        self.assertFalse(found.with_user(self.bob).search([]))
        request.action_send()
        self.assertIn(annex, found.with_user(self.bob).search([]))
        with self.assertRaises(AccessError):
            page.with_user(self.bob).name = "Mine"
        with self.assertRaises(AccessError):
            found.with_user(self.bob).create(
                {
                    "request_id": self.draft().id,
                    "name": "Mine",
                    "file": base64.b64encode(pdf_of("Mine")),
                }
            )

    def test_from_the_send_window(self):
        files = self.env["ir.attachment"].create(
            [
                {"name": "Terms.pdf", "raw": pdf_of("Terms")},
                {"name": "Prices.pdf", "raw": pdf_of("Prices", "More prices")},
            ]
        )
        request = self.send(self.signer_a, document_ids=[(6, 0, files.ids)])
        self.assertEqual(
            request.pan_document_ids.mapped(lambda d: (d.name, d.pages))[1:],
            [("Terms", "2"), ("Prices", "3-4"), ("Signatures", "5")],
        )
        self.assertEqual({i["page"] for i in request.signatory_data.values()}, {5})
        self.assertEqual(request.state, "0_sent")


@tagged("post_install", "-at_install")
class TestAssets(TransactionCase):
    def test_no_tour_of_an_older_odoo(self):
        """It asks for a module that is gone, and then no browser test of any app starts."""
        paths = self.env["ir.asset"]._get_asset_paths("web.assets_tests", {})
        self.assertFalse([path for path, *_rest in paths if "sign_tour" in path])


@tagged("post_install", "-at_install")
class TestDocumentsPortal(SignerCase, TemplateCase, HttpCase):
    def test_the_signer_sees_and_downloads_each(self):
        request = self.draft()
        self.env["pan.sign.document"].create(
            {
                "request_id": request.id,
                "name": "Annex",
                "file": base64.b64encode(pdf_of("Annex")),
            }
        )
        request.action_send()
        signer = request.signer_ids.sudo()
        info = self.sign(signer)
        documents = info["pan_sign"]["documents"]
        self.assertEqual(
            [(d["name"], d["page"]) for d in documents], [("Lease", 1), ("Annex", 2)]
        )
        base = f"/pan_sign/signed/{signer.id}/{signer.access_token}"
        page = self.url_open(signer.access_url)
        self.assertIn(f"{base}/{documents[1]['id']}", page.text)
        part = self.url_open(f"{base}/{documents[1]['id']}")
        self.assertEqual(words(part.content), ["Annex"])
        other = self.draft()
        self.assertEqual(self.url_open(f"{base}/{other.id + 999}").status_code, 404)
        url = f"/pan_sign/document/{documents[0]['id']}"
        self.authenticate("make_bob", "make_bob")
        self.assertEqual(self.url_open(url).status_code, 404)
        self.authenticate("make_ann", "make_ann")
        self.assertEqual(self.url_open(url).status_code, 200)
