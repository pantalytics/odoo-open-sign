from odoo import api, models


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    @api.model
    def _pan_sign_icon(self):
        """Our icon in the menu, if the menu is still there."""
        menu = self.env.ref("sign_oca.sign_oca_root_menu", raise_if_not_found=False)
        if menu and menu.web_icon == "sign_oca,static/description/icon.png":
            menu.web_icon = "pan_sign,static/description/icon.png"
