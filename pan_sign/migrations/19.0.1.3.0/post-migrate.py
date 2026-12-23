from odoo import SUPERUSER_ID, api
from odoo.addons.pan_sign.hooks import clean_messages


def migrate(cr, version):
    """Signing links leave the messages that were kept before this version."""
    clean_messages(api.Environment(cr, SUPERUSER_ID, {}))
