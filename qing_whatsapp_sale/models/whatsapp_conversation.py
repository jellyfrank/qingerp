from odoo import fields, models, _
from odoo.exceptions import UserError


class WhatsappConversation(models.Model):
    _inherit = 'qing.whatsapp.conversation'

    def _compute_sale_order_count(self):
        SaleOrder = self.env['sale.order']
        domain = [('qing_conversation_id', 'in', self.ids)]
        counts = {conversation.id: count for conversation, count in SaleOrder._read_group(domain, ['qing_conversation_id'], ['__count'])}
        for conversation in self:
            conversation.sale_order_count = counts.get(conversation.id, 0)

    sale_order_count = fields.Integer(string='Quotations', compute='_compute_sale_order_count',
                                      groups='sales_team.group_sale_salesman')

    sale_order_ids = fields.One2many('sale.order', 'qing_conversation_id')

    def action_view_quotations(self):
        """Smart button: the quotations and orders made from this conversation."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('sale.action_quotations_with_onboarding')
        action.update({'domain': [('qing_conversation_id', '=', self.id)],
                       'context': {'default_partner_id': self.partner_id.id, 'default_company_id': self.company_id.id,
                                   'default_qing_conversation_id': self.id}})
        return action

    def action_new_quotation(self):
        self.ensure_one()
        self._check_sender()
        if not self.partner_id:
            raise UserError(_('Link a customer contact before creating a quotation.'))
        self.env['sale.order'].check_access('create')
        return {'type': 'ir.actions.act_window', 'res_model': 'sale.order', 'view_mode': 'form',
            'context': {'default_partner_id': self.partner_id.id, 'default_company_id': self.company_id.id,
                        'default_qing_conversation_id': self.id}}
