from odoo import SUPERUSER_ID, api
from odoo.addons.pan_sign.hooks import tell_prints_apart


def migrate(cr, version):
    """At the end, because the names are of records of any app."""
    tell_prints_apart(api.Environment(cr, SUPERUSER_ID, {}))
