from odoo import fields, models


class PanSignTag(models.Model):
    _name = "pan.sign.tag"
    _description = "Sign Tag"
    _order = "name"

    name = fields.Char(required=True, translate=True)
    color = fields.Integer()

    _name_unique = models.Constraint("unique(name)", "This tag exists already.")
