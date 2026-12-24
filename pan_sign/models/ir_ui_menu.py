import base64
import hashlib

from odoo import api, models

OURS = "pan_sign,static/description/icon.png"
THEIRS = "sign_oca,static/description/icon.png"
# The sha256 of every icon.png we shipped, the one of now last.
PICTURES = (
    "0838ff13730c9c662f35242db417f7a689c549feee250246bba7b7d3ad1835e5",
    "1ba4fdeb77fb45222b06b7782a1def7cf162e922850ecb2d8997a0bf5a513799",
    "82d4449d66f9ec7a28d16cd5a0ef013126ddcd3cc3d251fdb702ccfb281f5ebe",
)


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    @api.model
    def _pan_sign_icon(self):
        """Our icon in the menu, if the menu is still there. Odoo keeps a copy of the
        picture, so an older one of ours is replaced too. What somebody chose or
        uploaded stays."""
        menu = self.env.ref("sign_oca.sign_oca_root_menu", raise_if_not_found=False)
        if menu and menu._pan_sign_picture() in ("theirs", "old"):
            menu.web_icon = OURS

    def _pan_sign_picture(self):
        """Whose picture the menu shows: "theirs", "old" or "ours", else False."""
        stored = base64.b64decode(self.web_icon_data or b"")
        if self.web_icon == THEIRS:
            icon = base64.b64decode(self._compute_web_icon_data(THEIRS) or b"")
            return stored in (b"", icon) and "theirs"
        if self.web_icon == OURS:
            picture = hashlib.sha256(stored).hexdigest()
            if picture in PICTURES:
                return "ours" if picture == PICTURES[-1] else "old"
        return False
