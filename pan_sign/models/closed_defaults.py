from odoo import api, models


class PanSignClosed(models.AbstractModel):
    """For models with fields that only our own code fills in.

    Odoo takes a value that was not given from ``default_*`` in the context or from the
    defaults a user saved, also for a record that is made with all rights. Of these
    fields it has to be the default of the field itself, or nothing.
    """

    _name = "pan.sign.closed"
    _description = "Fields without defaults of a user"

    def _pan_closed_fields(self):
        """Without those that are always closed: see below."""
        return set()

    def _pan_is_closed(self, name, closed):
        field = self._fields.get(name)
        return bool(field) and (
            name in closed
            # A default for the lines would bring closed fields of the lines along.
            or field.type == "one2many"
            or bool(field.compute and field.readonly and not field.inverse)
        )

    @api.model
    def default_get(self, fields):
        closed = set(self._pan_closed_fields())
        closed = {name for name in fields if self._pan_is_closed(name, closed)}
        values = super().default_get([name for name in fields if name not in closed])
        for name in closed:
            field = self._fields[name]
            if field.default:
                value = field.convert_to_cache(field.default(self), self, False)
                value = field.convert_to_record(value, self)
                values[name] = field.convert_to_write(value, self)
        return values
