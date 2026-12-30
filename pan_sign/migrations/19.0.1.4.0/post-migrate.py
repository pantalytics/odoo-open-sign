from odoo import SUPERUSER_ID, api
from odoo.addons.pan_sign.hooks import decide_where_to_post


def migrate(cr, version):
    """Requests that are open post on their record only if their sender may."""
    decide_where_to_post(api.Environment(cr, SUPERUSER_ID, {}))
