from odoo import api, fields, models
from odoo.exceptions import ValidationError


class DeliveryTrackingCarrier(models.Model):
    _name = 'qing.delivery.tracking.carrier'
    _description = '17TRACK Carrier'
    _order = 'name, id'
    _rec_names_search = ['name', 'code']

    @api.constrains('code')
    def _check_code(self):
        for carrier in self:
            if not carrier.code.isdigit():
                raise ValidationError(self.env._('A 17TRACK carrier code contains digits only.'))

    @api.depends('name', 'code')
    def _compute_display_name(self):
        for carrier in self:
            carrier.display_name = f'{carrier.name} ({carrier.code})' if carrier.code else carrier.name

    @api.model
    def _track17_from_code(self, code):
        """Return the carrier of a code sent by 17TRACK, adding it to the list when it is new."""
        code = str(code)
        carrier = self.sudo().with_context(active_test=False).search([('code', '=', code)], limit=1)
        return carrier or self.sudo().create({'code': code, 'name': self.env._('Carrier %s', code)})

    active = fields.Boolean(default=True)
    code = fields.Char(string='17TRACK Code', required=True, index=True)
    name = fields.Char(required=True)

    _code_unique = models.Constraint('UNIQUE(code)', 'This 17TRACK carrier code already exists.')
