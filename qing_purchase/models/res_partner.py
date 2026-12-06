from odoo import models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def action_qing_purchase_history(self):
        self.ensure_one()
        self.check_access('read')
        lines = self.env['purchase.order.line']
        domain = lines._qing_purchase_history_domain(self, self.env.company)
        list_view = self.env.ref('qing_purchase.view_purchase_history_list')
        search_view = self.env.ref('qing_purchase.view_purchase_history_search')
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('RFQ Details'),
            'res_model': 'purchase.order.line',
            'views': [(list_view.id, 'list')],
            'search_view_id': (search_view.id, False),
            'domain': list(domain),
        }
