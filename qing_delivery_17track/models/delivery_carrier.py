from datetime import timedelta

from odoo import fields, models

from .delivery_tracking import MAX_AGE_DAYS

LINK_LIMIT = 2000


class DeliveryCarrier(models.Model):
    _inherit = 'delivery.carrier'

    def _track17_link_recent_pickings(self):
        """Start tracking the transfers shipped before 17TRACK tracking was turned on."""
        domain = [
            ('carrier_id', 'in', self.ids),
            ('carrier_tracking_ref', '!=', False),
            ('state', '!=', 'cancel'),
            ('create_date', '>=', fields.Datetime.now() - timedelta(days=MAX_AGE_DAYS)),
            ('track17_tracking_ids', '=', False),
        ]
        self.env['stock.picking'].sudo().search(domain, limit=LINK_LIMIT)._track17_link_trackings()

    track17_carrier_id = fields.Many2one(
        'qing.delivery.tracking.carrier', string='17TRACK Carrier', ondelete='restrict',
        help='Carrier that issues the tracking numbers. Leave empty to let 17TRACK detect it.',
    )
    track17_enabled = fields.Boolean(
        string='Track with 17TRACK',
        help='Register the tracking numbers of transfers using this delivery method with 17TRACK '
             'and keep their status up to date. Each registered number consumes 17TRACK quota.',
    )

    def write(self, vals):
        result = super().write(vals)
        if vals.get('track17_enabled'):
            self._track17_link_recent_pickings()
        return result
