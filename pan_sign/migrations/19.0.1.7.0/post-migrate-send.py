from odoo import SUPERUSER_ID, api
from odoo.tools import convert_file

NEW = ("ir_cron_sign_scheduled", "mail_template_sign_copy")


def migrate(cr, version):
    """What new databases get from data/send_data.xml. Once: afterwards it is theirs."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    known = env["ir.model.data"].search_count(
        [("module", "=", "pan_sign"), ("name", "in", NEW)]
    )
    if not known:
        convert_file(env, "pan_sign", "data/send_data.xml", {}, "init", True)
