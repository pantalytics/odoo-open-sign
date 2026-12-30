from odoo import SUPERUSER_ID, api
from odoo.addons.pan_sign.hooks import remember_open_documents


def migrate(cr, version):
    """An open request keeps the hash of its document, also when it went out before."""
    remember_open_documents(api.Environment(cr, SUPERUSER_ID, {}))
