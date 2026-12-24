import base64
import hashlib
from unittest.mock import patch

from odoo.modules import Manifest
from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open
from odoo.tools.convert import convert_file

from ..models import ir_ui_menu

THEIRS = "sign_oca,static/description/icon.png"
OURS = "pan_sign,static/description/icon.png"


@tagged("post_install", "-at_install")
class TestMenuIcon(TransactionCase):
    """The home screen shows our icon, also after an upgrade."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.menu = cls.env.ref("sign_oca.sign_oca_root_menu")
        with file_open(OURS.replace(",", "/"), "rb") as icon:
            cls.now = icon.read()
        with file_open("base/static/description/icon.png", "rb") as icon:
            cls.other = icon.read()

    def upgrade(self):
        self.assertIn("views/menus.xml", Manifest.for_addon("pan_sign")["data"])
        convert_file(self.env, "pan_sign", "views/menus.xml", {}, mode="update")

    def assertPicture(self, web_icon, picture):
        self.assertEqual(self.menu.web_icon, web_icon)
        self.assertEqual(base64.b64decode(self.menu.web_icon_data), picture)

    def test_installed(self):
        self.assertPicture(OURS, self.now)

    def test_upgraded(self):
        self.menu.web_icon = THEIRS
        self.upgrade()
        self.assertPicture(OURS, self.now)

    def test_older_picture_of_ours(self):
        """Odoo kept the picture of the version that was installed first."""
        self.menu.web_icon_data = base64.b64encode(self.other)
        older = hashlib.sha256(self.other).hexdigest()
        with patch.object(ir_ui_menu, "PICTURES", (older, *ir_ui_menu.PICTURES)):
            self.upgrade()
        self.assertPicture(OURS, self.now)

    def test_uploaded_picture_stays(self):
        """Uploading one on the menu leaves the path as it was."""
        for web_icon in (OURS, THEIRS):
            with self.subTest(web_icon):
                self.menu.web_icon = web_icon
                self.menu.web_icon_data = base64.b64encode(self.other)
                self.upgrade()
                self.assertPicture(web_icon, self.other)

    def test_own_choice_stays(self):
        self.menu.web_icon = "base,static/description/icon.png"
        self.upgrade()
        self.assertPicture("base,static/description/icon.png", self.other)

    def test_menu_that_is_gone(self):
        self.menu.unlink()
        self.upgrade()

    def test_the_picture_of_now_is_in_the_list(self):
        """A new icon.png: add its sha256 at the end, or the next one does not reach
        the databases that have this one."""
        now = hashlib.sha256(self.now).hexdigest()
        self.assertEqual(ir_ui_menu.PICTURES[-1], now)
