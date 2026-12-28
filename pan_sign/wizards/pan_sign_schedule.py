from odoo import fields, models


class PanSignSchedule(models.TransientModel):
    _name = "pan.sign.schedule"
    _description = "Send a request later"

    request_id = fields.Many2one("sign.oca.request", required=True, ondelete="cascade")
    scheduled_on = fields.Datetime(string="Send on", required=True)

    def action_schedule(self):
        self.ensure_one()
        self.request_id._pan_schedule(self.scheduled_on)
        return {"type": "ir.actions.act_window_close"}
