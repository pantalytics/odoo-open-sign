import base64

from odoo.exceptions import ValidationError
from odoo.orm.models import NO_ACCESS
from odoo.tests import TransactionCase, new_test_user, tagged

from .common import pdf_of
from .test_replace import ReplaceCase

WHEN = "2020-02-02 02:02:02"
FORGED = {
    "binary": "Rm9yZ2Vk",
    "boolean": True,
    "char": "Forged",
    "date": "2020-02-02",
    "datetime": WHEN,
    "float": 7.5,
    "html": "Forged",
    "integer": 77,
    "json": {"9": "Forged"},
    "text": "Forged",
}


@tagged("post_install", "-at_install")
class TestClosedDefaults(ReplaceCase, TransactionCase):
    """What a user saves as a default, or sends along, is no evidence and no status."""

    def forged(self, model):
        """A value for every closed field of the model."""
        values = {}
        closed = set(model._pan_closed_fields())
        for name, field in model._fields.items():
            if (
                not field.store
                or name == "id"
                or not model._pan_is_closed(name, closed)
            ):
                continue
            if field.type == "many2one":
                other = self.env[field.comodel_name].sudo().search([], limit=2)
                # Somebody or something else than it would be by itself.
                own = {self.ann, self.ann.partner_id, self.env.company}
                values[name] = next((r.id for r in other if r not in own), False)
            elif field.type == "selection":
                values[name] = field.get_values(self.env)[-1]
            elif field.type in FORGED:
                values[name] = FORGED[field.type]
        return {name: value for name, value in values.items() if value}

    def ways(self, model, values, su=True):
        """The context for each way to send these along."""
        yield (
            "context",
            {
                f"default_{name}": value
                for name, value in values.items()
                # Odoo refuses these itself, but not with all rights.
                if su or model._fields[name].groups != NO_ACCESS
            },
        )
        # Whatever Odoo lets a user save.
        Default = self.env["ir.default"].with_user(self.ann).sudo()
        for name, value in values.items():
            Default.set(model._name, name, value, user_id=self.ann.id)
        self.assertEqual(
            Default._get_model_defaults(model._name).keys() & values.keys(),
            values.keys(),
        )
        yield "ir.default", {}
        Default.sudo().search([("user_id", "=", self.ann.id)]).unlink()

    def kept(self, record, name):
        record = record.sudo().with_context(bin_size=False)
        value = record[name]
        field = record._fields[name]
        if field.type == "many2one":
            return value.id
        if field.type == "binary":
            return value and value.decode()
        if field.type in ("date", "datetime"):
            return value and field.to_string(value)
        return value

    def check(self, model, make, needed, su=True, given=()):
        """`make` a record with a context, all ways: no forged value is in it."""
        values = self.forged(model)
        for name in given:
            values.pop(name, None)
        self.assertGreaterEqual(values.keys(), needed)
        for way, context in self.ways(model, values, su):
            records = make(context)
            self.assertTrue(records)
            for name, value in values.items():
                for record in records:
                    with self.subTest(way=way, field=name):
                        self.assertNotEqual(self.kept(record, name), value)

    def test_a_signer(self):
        request = self.draft(self.signer_a)
        Signer = self.env["sign.oca.request.signer"]
        for su in (False, True):
            self.check(
                Signer,
                lambda context, su=su: (
                    Signer.with_user(self.ann)
                    .sudo(su)
                    .with_context(**context)
                    .create(
                        {
                            "request_id": request.id,
                            "partner_id": self.signer_b.id,
                            "role_id": self.other_role.id,
                        }
                    )
                ),
                Signer._pan_evidence_fields() - {"altered_hash"},
                su,
            )

    def test_who_comes_instead_of_a_signer(self):
        Signer = self.env["sign.oca.request.signer"]
        values = self.forged(Signer)
        # Those are written when somebody is asked.
        asked = {"access_token", "pan_email", "pan_last_mail_id", "sequence_id"}
        for way, context in self.ways(Signer, values):
            request = self.out(self.signer_a | self.signer_b)
            old = request.signer_ids[0]
            wizard = (
                self.env["pan.sign.replace"]
                .with_user(self.ann)
                .create({"signer_id": old.id, "partner_id": self.bob.partner_id.id})
            )
            wizard.with_context(**context).action_replace()
            new = request.signer_ids.filtered(
                lambda s: s.partner_id == self.bob.partner_id
            )
            for name in values.keys() - asked:
                with self.subTest(way=way, field=name):
                    self.assertFalse(new.sudo()[name])
            self.assertTrue(new.sudo().sequence_id)
            self.assertNotEqual(new.sudo().access_token, "Forged")
            self.sign_all(request.signer_ids - new)
            self.assertEqual(request.state, "0_sent")
            self.sign_all(new)
            self.assertEqual(request.state, "2_signed")
            self.assertFalse(request.pan_altered)

    def test_a_request(self):
        Request = self.env["sign.oca.request"]
        self.env["pan.sign.share"].with_user(self.ann).create(
            {"template_id": self.template.id}
        )
        for su in (False, True):
            self.check(
                Request,
                lambda context, su=su: (
                    Request.with_user(self.ann)
                    .sudo(su)
                    .with_context(**context)
                    .create({"name": "New", "data": base64.b64encode(self.pdf)})
                ),
                Request._pan_status_fields(),
                su,
            )

    def test_the_lines_of_a_request(self):
        """They would come with all rights, and any value, where our code creates."""
        line = {
            "partner_id": self.signer_a.id,
            "role_id": self.role.id,
            "signed_on": WHEN,
        }
        request = (
            self.env["sign.oca.request"]
            .with_user(self.ann)
            .sudo()
            .with_context(default_signer_ids=[(0, 0, line)])
            .create({"name": "New", "data": base64.b64encode(self.pdf)})
        )
        self.assertFalse(request.signer_ids)

    def test_the_log(self):
        Log = self.env["sign.oca.request.log"]
        admin = new_test_user(self.env, "log_adm", "sign_oca.sign_oca_group_admin")
        request = self.draft(self.signer_a)
        for user in (self.ann, admin):
            self.ann = user
            self.check(
                Log,
                lambda context, user=user: (
                    request.with_user(user)
                    .with_context(**context)
                    ._set_action_log("view")
                ),
                {"date", "uid", "partner_id", "pan_note", "pan_hash", "pan_user_agent"},
                given=("request_id", "action"),
            )
            self.assertEqual(self.logs(request)[-1:].uid, user)

    def test_a_document(self):
        Document = self.env["pan.sign.document"]
        for parent in ("request", "template"):

            def make(context, parent=parent):
                made = (
                    self.draft()
                    if parent == "request"
                    else self.make_template(self.role)
                )
                Document.with_user(self.ann).with_context(**context).create(
                    {
                        f"{parent}_id": made.id,
                        "name": "Annex",
                        "file": base64.b64encode(pdf_of("A", "B", "C")),
                    }
                )
                self.assertEqual(made.pan_document_ids.mapped("pages"), ["1", "2-4"])
                return made.pan_document_ids

            self.check(Document, make, {"file_hash", "first_page", "last_page"})

    def test_a_template(self):
        Template = self.env["sign.oca.template"]
        self.check(
            Template,
            lambda context: (
                Template.with_user(self.ann)
                .sudo()
                .with_context(**context)
                .create({"name": "New", "data": base64.b64encode(self.pdf)})
            ),
            {"pan_joined_hash"},
        )

    def test_a_public_link(self):
        Share = self.env["pan.sign.share"]
        for su in (False, True):
            self.check(
                Share,
                lambda context, su=su: (
                    Share.with_user(self.ann)
                    .sudo(su)
                    .with_context(**context)
                    .create({"template_id": self.template.id})
                ),
                {"access_token", "copies", "user_id"},
                su,
            )

    def test_a_signature_always_gets_its_hash(self):
        request = self.draft()
        request.signer_ids.sequence_id = False
        request.action_send()
        self.sign_all(request.signer_ids)
        self.assertEqual(request.state, "2_signed")
        self.assertTrue(request.signer_ids.inalterable_hash)
        self.assertFalse(request.pan_altered)

    def test_other_defaults_still_work(self):
        Request = self.env["sign.oca.request"].with_user(self.ann)
        self.env["ir.default"].with_user(self.ann).set(
            Request._name, "pan_reminder_days", 9, user_id=True
        )
        values = {"name": "New", "data": base64.b64encode(self.pdf)}
        request = Request.with_context(default_pan_in_order=True).create(values)
        self.assertEqual(request.pan_reminder_days, 9)
        self.assertTrue(request.pan_in_order)

    def test_pages_that_do_not_fit_are_not_sent(self):
        for pages in ((1, 3, 4, 4), (1, 1, 2, 3), (1, 1, 3, 5), (0, 0, 2, 4)):
            request = self.draft()
            Document = self.env["pan.sign.document"].with_user(self.ann)
            file = base64.b64encode(pdf_of("A", "B", "C"))
            annex = {"request_id": request.id, "name": "Annex", "file": file}
            Document.create(annex)
            first, second = request.pan_document_ids
            first.sudo().write({"first_page": pages[0], "last_page": pages[1]})
            second.sudo().write({"first_page": pages[2], "last_page": pages[3]})
            with self.assertRaisesRegex(ValidationError, "The documents changed"):
                request.action_send()
            # What it says to do helps.
            second.unlink()
            Document.create(annex)
            self.assertEqual(request.pan_document_ids.mapped("pages"), ["1", "2-4"])
            request._pan_check_documents()

    def test_a_document_with_its_request_in_the_context(self):
        for parent in ("request", "template"):
            made = (
                self.draft() if parent == "request" else self.make_template(self.role)
            )
            self.env["pan.sign.document"].with_user(self.ann).with_context(
                **{f"default_{parent}_id": made.id}
            ).create({"name": "Annex", "file": base64.b64encode(pdf_of("Annex"))})
            self.assertEqual(made.pan_document_ids.mapped("name"), ["Lease", "Annex"])
            self.assertEqual(made.pan_document_ids.mapped("pages"), ["1", "2"])
