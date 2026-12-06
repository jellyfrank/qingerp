from odoo import models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def _action_done(self):
        candidates = self.filtered(lambda picking: picking.state != 'done' and picking.picking_type_code == 'outgoing')
        result = super()._action_done()
        shipped = candidates.filtered(lambda picking: picking.state == 'done' and picking.sale_id
                                       and picking.location_dest_id.usage == 'customer')
        for picking in shipped:
            picking.sale_id._qing_wechat_order_notice('shipped', f'picking-{picking.id}', picking=picking)
        return result
