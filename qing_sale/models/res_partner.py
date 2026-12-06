from odoo import models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def action_qing_quotation_details(self):
        self.ensure_one()
        self.check_access('read')
        lines = self.env['sale.order.line']
        domain = lines._qing_quotation_history_domain(self, self.env.company)
        action = self.env['ir.actions.actions']._for_xml_id('qing_sale.action_quotation_details')
        action['domain'] = domain
        return action
