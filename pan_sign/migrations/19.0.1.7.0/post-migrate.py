from odoo import SUPERUSER_ID, api
from odoo.addons.pan_sign.hooks import add_field_types, remember_fields


def migrate(cr, version):
    """The new types of fields, and the hash of the fields of what is out already."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    add_field_types(env)
    remember_fields(env)
