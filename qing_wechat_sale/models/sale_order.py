import logging
from uuid import uuid4

from odoo import fields, models

_logger = logging.getLogger(__name__)


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _qing_wechat_order_notice(self, event, key, *, picking=None):
        for order in self.sudo():
            values = {
                'order': order.name, 'amount': str(order.amount_total),
                'date': fields.Datetime.to_string(order.date_order),
                'status': event, 'salesperson': order.user_id.name,
                'tracking': picking.carrier_tracking_ref if picking and 'carrier_tracking_ref' in picking._fields else '-',
                'carrier': picking.carrier_id.name if picking and 'carrier_id' in picking._fields else '-',
            }
            try:
                with self.env.cr.savepoint():
                    self.env['qing.wechat.scenario']._notify(event, f'{order.id}:{key}', order.partner_id,
                                                            order.company_id, values=values)
            except Exception:
                _logger.exception('Unable to queue WeChat %s event on order %s', event, order.id)

    qing_wechat_transition_id = fields.Char(copy=False, readonly=True, groups='base.group_system')

    def action_confirm(self):
        result = super().action_confirm()
        confirmed = self.filtered(lambda order: order.state == 'sale')
        if confirmed:
            key = uuid4().hex
            confirmed.sudo().qing_wechat_transition_id = key
            confirmed._qing_wechat_order_notice('confirmed', key)
        return result

    def _action_cancel(self):
        pending = self.filtered(lambda order: order.state != 'cancel')
        result = super()._action_cancel()
        cancelled = pending.filtered(lambda order: order.state == 'cancel')
        if cancelled:
            key = uuid4().hex
            cancelled.sudo().qing_wechat_transition_id = key
            cancelled._qing_wechat_order_notice('cancelled', key)
        return result
