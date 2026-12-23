from odoo import SUPERUSER_ID, api
from odoo.addons.pan_sign.hooks import remember_what_was_kept


def migrate(cr, version):
    """A contact merged after signing and a file that was never kept are no alteration."""
    remember_what_was_kept(api.Environment(cr, SUPERUSER_ID, {}))
