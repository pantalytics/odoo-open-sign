from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _get_translation_frontend_modules_name(cls):
        """The page of the signer has words of these two in its scripts."""
        return [
            *super()._get_translation_frontend_modules_name(),
            "sign_oca",
            "pan_sign",
        ]
