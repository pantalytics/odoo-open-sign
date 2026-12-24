from odoo import api, models
from odoo.tools.translate import code_translations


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

    @api.model
    def _get_translations_for_webclient(self, modules, lang):
        """What the scripts of sign_oca say, in our words.

        The web client looks in the words of the module itself first, then in one
        list of all modules, where the last to come wins: Odoo has another Dutch
        word for "Main actions".
        """
        modules, params = super()._get_translations_for_webclient(modules, lang)
        if "sign_oca" in modules:
            ours = code_translations.get_web_translations("pan_sign", lang)
            modules["sign_oca"] = {
                "messages": (*modules["sign_oca"]["messages"], *ours["messages"])
            }
        return modules, params
