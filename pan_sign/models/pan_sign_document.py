import base64

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.pdf import merge_pdf

from . import pdf_pages


class PanSignDocument(models.Model):
    """One of the documents that are sent and signed together.

    The request, or the template, has them joined in one PDF: that is what is signed,
    hashed and kept. This says what each was and on which of its pages it is. A request
    or template with one document has none of these.
    """

    _name = "pan.sign.document"
    _description = "Document of a signature request"
    _order = "sequence, id"

    request_id = fields.Many2one("sign.oca.request", index=True, ondelete="cascade")
    template_id = fields.Many2one("sign.oca.template", index=True, ondelete="cascade")
    sequence = fields.Integer(default=10)
    name = fields.Char(required=True)
    file = fields.Binary(string="File", required=True, attachment=True)
    file_hash = fields.Char(string="SHA-256", readonly=True)
    first_page = fields.Integer(readonly=True)
    last_page = fields.Integer(readonly=True)
    pages = fields.Char(compute="_compute_pages")

    _one_parent = models.Constraint(
        "CHECK((request_id IS NULL) != (template_id IS NULL))",
        "A document belongs to one request or one template.",
    )

    @api.depends("first_page", "last_page")
    def _compute_pages(self):
        for document in self:
            first, last = document.first_page, document.last_page
            document.pages = f"{first}-{last}" if last > first else str(first or "")

    def _pan_parent(self):
        self.ensure_one()
        return self.request_id or self.template_id

    def _pan_check_open(self):
        for request in self.sudo().request_id:
            request.sudo(False)._pan_check_unlocked()

    def _pan_content(self):
        self.ensure_one()
        return base64.b64decode(self.with_context(bin_size=False).file or b"")

    @api.model_create_multi
    def create(self, vals_list):
        """Joined to what is there. Which pages it gets, and its hash, are ours to say."""
        if self.env.su and self.env.context.get("pan_documents_placed"):
            return super().create(vals_list)
        for vals in vals_list:
            for name in ("file_hash", "first_page", "last_page"):
                vals.pop(name, None)
            pdf = base64.b64decode(vals.get("file") or b"")
            pdf_pages.checked_page_count(self.env, pdf)
            vals["file_hash"] = pdf_pages.sha256(pdf)
            vals["name"] = without_extension(vals.get("name")) or self.env._("Document")
        for name in ("request_id", "template_id"):
            ids = {vals[name] for vals in vals_list if vals.get(name)}
            for parent in self.env[self._fields[name].comodel_name].browse(ids):
                parent.check_access("write")
                parent._pan_first_document()
        documents = super().create(vals_list)
        documents._pan_check_open()
        documents._pan_join_parents()
        return documents

    def write(self, vals):
        fixed = {"file", "file_hash", "first_page", "last_page"}
        if not self.env.su and (fixed | {"request_id", "template_id"}) & vals.keys():
            raise UserError(
                self.env._("Remove this document and add the other one instead.")
            )
        if not self.env.su:
            self._pan_check_open()
        result = super().write(vals)
        if "sequence" in vals:
            self._pan_join_parents()
        return result

    def unlink(self):
        if not self.env.su:
            self._pan_check_open()
        parents = [self.sudo().request_id, self.sudo().template_id]
        result = super().unlink()
        for parent in [*parents[0].exists(), *parents[1].exists()]:
            if not parent._pan_documents():
                raise UserError(self.env._("Keep at least one document."))
            parent.with_env(self.env)._pan_join_documents()
        return result

    def _pan_join_parents(self):
        for parent in [*self.request_id, *self.template_id]:
            parent._pan_join_documents()

    def action_pan_download(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_url",
            "url": f"/pan_sign/document/{self.id}",
            "target": "download",
        }


def without_extension(name):
    name = (name or "").strip()
    return name[:-4] if name.lower().endswith(".pdf") else name


class PanSignDocuments(models.AbstractModel):
    """A request or a template: a PDF with fields on it, of one or more documents."""

    _name = "pan.sign.documents"
    _description = "PDF of one or more documents"

    pan_document_count = fields.Integer(compute="_compute_pan_document_count")

    def _compute_pan_document_count(self):
        for record in self:
            record.pan_document_count = len(record.sudo().pan_document_ids)

    def _pan_documents(self):
        """In their order, as it is in the database."""
        self.ensure_one()
        return (
            self.env["pan.sign.document"]
            .sudo()
            .search([(self._pan_document_parent, "=", self.id)])
        )

    def _pan_envelope(self):
        """The documents, when there is more than one to tell apart."""
        documents = self._pan_documents()
        return documents if len(documents) > 1 else documents.browse()

    def _pan_place(self, files):
        """Join these: a list of (name, PDF). Each has been checked. One is no list."""
        self.ensure_one()
        if len(files) > 1:
            self._pan_place_documents(
                (name, pdf, pdf_pages.page_count(pdf)) for name, pdf in files
            )

    def _pan_place_documents(self, files):
        first = 1
        vals_list = []
        for sequence, (name, pdf, count) in enumerate(files, 1):
            vals_list.append(
                {
                    self._pan_document_parent: self.id,
                    "sequence": sequence,
                    "name": without_extension(name) or self.env._("Document"),
                    "file": base64.b64encode(pdf),
                    "file_hash": pdf_pages.sha256(pdf),
                    "first_page": first,
                    "last_page": first + count - 1,
                }
            )
            first += count
        self.env["pan.sign.document"].sudo().with_context(
            pan_documents_placed=True
        ).create(vals_list)
        self.invalidate_recordset(["pan_document_ids", "pan_document_count"])

    def _pan_copy_documents(self, source):
        """The same PDF as the source, so the same documents on the same pages."""
        self.ensure_one()
        if self._pan_documents():
            return
        self._pan_place_documents(
            (d.name, d._pan_content(), d.last_page - d.first_page + 1)
            for d in source._pan_documents()
        )

    def _pan_first_document(self):
        """What is here before a second one is added becomes the first."""
        self.ensure_one()
        pdf = base64.b64decode(self.with_context(bin_size=False).data or b"")
        if self._pan_documents() or not pdf:
            return
        count = pdf_pages.checked_page_count(self.env, pdf)
        self._pan_place_documents([(self.filename or self.name, pdf, count)])

    def _pan_join_documents(self):
        """Join them again in their order, with each field on the page it was on."""
        self.ensure_one()
        documents = self._pan_documents()
        contents = {d: d._pan_content() for d in documents}
        moved = {}
        first = 1
        places = []
        for document in documents:
            was = document.first_page
            if was:
                count = document.last_page - was + 1
                moved.update({was + n: first + n for n in range(count)})
            else:
                count = pdf_pages.page_count(contents[document])
            places.append((first, first + count - 1))
            first += count
        if [(d.first_page, d.last_page) for d in documents] == places:
            if pdf_pages.page_count(self._pan_own_pdf()) == first - 1:
                return
        for document, (start, end) in zip(documents, places, strict=True):
            document.write({"first_page": start, "last_page": end})
        self.sudo().write({"data": base64.b64encode(merge_pdf(contents.values()))})
        self.sudo()._pan_move_fields(moved)
        self.invalidate_recordset(["pan_document_ids", "pan_document_count"])

    def _pan_own_pdf(self):
        return base64.b64decode(self.sudo().with_context(bin_size=False).data or b"")

    def _pan_check_joined(self, vals):
        """The joined PDF is not replaced under the list of what is in it."""
        if (
            "data" in vals
            and not self.env.su
            and any(record.sudo().pan_document_ids for record in self)
        ):
            raise UserError(
                self.env._("Add or remove a document in the list of documents instead.")
            )


class SignOcaRequest(models.Model):
    _name = "sign.oca.request"
    _inherit = ["sign.oca.request", "pan.sign.documents"]
    _pan_document_parent = "request_id"

    pan_document_ids = fields.One2many(
        "pan.sign.document", "request_id", string="Documents"
    )

    @api.model_create_multi
    def create(self, vals_list):
        """However it is made from a template, it knows the documents of it."""
        requests = super().create(vals_list)
        for request in requests:
            template = request.sudo().template_id
            if template.pan_document_ids and (
                template._pan_own_pdf() == request._pan_own_pdf()
            ):
                request._pan_copy_documents(template)
        return requests

    def _pan_move_fields(self, moved):
        """In the order of the pages, which is the order Next goes through them."""
        items = [
            dict(item, page=moved[item["page"]])
            for item in (self.signatory_data or {}).values()
            if item["page"] in moved
        ]
        items.sort(key=lambda i: (i["page"], i["position_y"], i["position_x"]))
        self.signatory_data = {
            str(n): dict(item, id=n, tabindex=n) for n, item in enumerate(items, 1)
        }

    def copy(self, default=None):
        copies = super().copy(default)
        for source, copied in zip(self, copies, strict=True):
            if "data" not in (default or {}):
                copied._pan_copy_documents(source)
        return copies

    def _pan_download_document(self, document):
        """One of the documents, cut from the file that everyone signed."""
        self.ensure_one()
        pdf = self._pan_cut(document)
        name = document.name
        if self.state == "2_signed":
            name = self._pan_signed_name(name)
        else:
            name = f"{name}.pdf"
        return name, pdf

    def _pan_cut(self, document):
        _name, pdf = self._pan_download()
        return pdf_pages.cut(pdf, document.first_page, document.last_page)


class SignOcaTemplate(models.Model):
    _name = "sign.oca.template"
    _inherit = ["sign.oca.template", "pan.sign.documents"]
    _pan_document_parent = "template_id"

    pan_document_ids = fields.One2many(
        "pan.sign.document", "template_id", string="Documents"
    )

    def write(self, vals):
        self._pan_check_joined(vals)
        return super().write(vals)

    def _pan_move_fields(self, moved):
        for item in self.item_ids:
            if item.page in moved:
                item.page = moved[item.page]
            else:
                item.unlink()

    def copy(self, default=None):
        copies = super().copy(default)
        for source, copied in zip(self, copies, strict=True):
            if "data" not in (default or {}):
                copied._pan_copy_documents(source)
        return copies
