from odoo import SUPERUSER_ID, api
from odoo.addons.pan_sign.hooks import open_to_administrators


def migrate(cr, version):
    """The app was in nobody's menu until somebody handed out its rights."""
    open_to_administrators(api.Environment(cr, SUPERUSER_ID, {}))
