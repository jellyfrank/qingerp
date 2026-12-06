from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class SaleOrder(models.Model):
    _inherit = 'sale.order'

    def _qing_whatsapp_recipients(self):
        """Conversations the current user may send this quotation through, most recent first.

        A quotation keeps answering in the conversation it was sent through. Before that, it
        goes to a conversation linked to the customer contact itself, in an active account of
        the order's company that the user sends from. Unlinked customers have none.
        """
        self.ensure_one()
        Conversation = self.env['qing.whatsapp.conversation']
        user = self.env.user
        if not self.partner_id or not user.has_group('qing_whatsapp.group_user'):
            return Conversation
        domain = [('partner_id', '=', self.partner_id.id), ('company_id', '=', self.company_id.id),
                  ('account_id.active', '=', True)]
        if not user.has_group('qing_whatsapp.group_manager'):
            domain.append(('account_id.operator_ids', 'in', user.ids))
        if self.qing_conversation_id:
            domain.append(('id', '=', self.qing_conversation_id.id))
        return Conversation.search(domain)

    def _qing_check_send(self, conversation=None):
        """Check this quotation may go out by WhatsApp and return the conversation it goes to.

        ``conversation`` must be one of the allowed conversations; without it the most recent
        one is used.
        """
        self.ensure_one()
        self.check_access('write')
        if not self.env.user.has_group('qing_whatsapp.group_user'):
            raise UserError(_('WhatsApp operator access is required.'))
        if self.state == 'cancel':
            raise UserError(_('A cancelled quotation cannot be sent.'))
        recipients = self._qing_whatsapp_recipients()
        if not recipients:
            if self.qing_conversation_id:
                raise UserError(_('Reply through the WhatsApp conversation linked to this quotation. '
                                  'It belongs to another customer or to an account you do not send from.'))
            raise UserError(_('This customer is not linked to a WhatsApp conversation you can send from. '
                              'Start a WhatsApp chat from the button next to their phone number, '
                              'or link the contact in the conversation.'))
        if conversation is None:
            conversation = recipients[:1]
        elif conversation not in recipients:
            raise ValidationError(_('The quotation must be sent through a WhatsApp conversation linked to its customer.'))
        conversation._check_sender()
        return conversation

    def _qing_check_payment_link(self):
        self.ensure_one()
        if not self._has_to_be_paid():
            raise UserError(_('This quotation does not currently require an online payment.'))

    def _qing_open_whatsapp_composer(self, payment_link=False):
        conversation = self._qing_check_send()
        wizard = self.env['qing.whatsapp.compose'].create({
            'sale_order_id': self.id,
            'sale_payment_link': payment_link,
            'account_id': conversation.account_id.id,
            'conversation_id': conversation.id,
            'number': conversation.number,
            'partner_id': self.partner_id.id,
            'kind': 'text' if payment_link else 'document',
        })
        wizard._prepare_sale_preview()
        return {'type': 'ir.actions.act_window', 'res_model': wizard._name, 'res_id': wizard.id,
                'view_mode': 'form', 'target': 'new',
                'name': _('Send payment link by WhatsApp') if payment_link else _('Send quotation by WhatsApp')}

    @api.depends('partner_id', 'company_id', 'qing_conversation_id')
    @api.depends_context('uid')
    def _compute_qing_whatsapp_bound(self):
        for order in self:
            order.qing_whatsapp_bound = bool(order._qing_whatsapp_recipients())

    qing_conversation_id = fields.Many2one('qing.whatsapp.conversation', copy=False, check_company=True)

    qing_whatsapp_bound = fields.Boolean(
        string='Customer on WhatsApp', compute='_compute_qing_whatsapp_bound',
        help='The customer is linked to a WhatsApp conversation you can send this quotation through.')

    def action_qing_whatsapp(self):
        return self._qing_open_whatsapp_composer()

    def action_qing_whatsapp_payment_link(self):
        return self._qing_open_whatsapp_composer(payment_link=True)

    def action_qing_conversation(self):
        self.ensure_one()
        self.check_access('read')
        if not self.qing_conversation_id:
            raise UserError(_('Send a WhatsApp quotation first.'))
        return self.qing_conversation_id.action_open_discuss()
