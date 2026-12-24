from odoo import SUPERUSER_ID, api
from odoo.addons.pan_sign import own_texts
from odoo.addons.pan_sign.hooks import speak_own_language


def migrate(cr, version):
    """Before the Dutch is loaded: a mail somebody rewrote keeps their words."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    own_texts.keep(env)
    speak_own_language(env)
