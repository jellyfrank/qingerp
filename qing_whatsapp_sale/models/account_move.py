from odoo import _, models
from odoo.exceptions import AccessError, UserError


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _qing_whatsapp_invoice_recipients(self):
        """Find existing conversations for the invoice contact or its linked sale."""
        self.ensure_one()
        self.check_access('read')
        Conversation = self.env['qing.whatsapp.conversation']
        if self.state != 'posted' or self.move_type != 'out_invoice' or not self.partner_id:
            return Conversation
        accounts = self.env['qing.whatsapp.account']._operated_by_user()
        domain = [('company_id', '=', self.company_id.id), ('account_id', 'in', accounts.ids)]

        # Only use linked sales from this invoice and commercial customer.
        orders = self.invoice_line_ids.sudo().sale_line_ids.order_id.filtered(
            lambda order: order.company_id == self.company_id
            and order.partner_id.commercial_partner_id == self.commercial_partner_id
        )
        order_conversations = orders.qing_conversation_id.filtered(
            lambda conversation: conversation.partner_id in orders.partner_id | self.partner_id
        )
        if order_conversations:
            linked = Conversation.search(domain + [('id', 'in', order_conversations.ids)])
            if linked:
                return linked

        recipients = Conversation.search(domain + [('partner_id', '=', self.partner_id.id)])
        if recipients:
            return recipients
        shipping = self.partner_shipping_id
        if shipping and shipping.commercial_partner_id == self.commercial_partner_id:
            return Conversation.search(domain + [('partner_id', '=', shipping.id)])
        return Conversation

    def _qing_check_invoice_recipient(self, conversation):
        self.ensure_one()
        self.check_access('read')
        if self.state != 'posted' or self.move_type != 'out_invoice':
            raise UserError(_('Only posted customer invoices can be sent by WhatsApp.'))
        if conversation not in self._qing_whatsapp_invoice_recipients():
            raise AccessError(_('The invoice customer or WhatsApp conversation changed. Open a new preview.'))
        conversation._check_sender()

    def action_qing_whatsapp_invoice(self):
        self.ensure_one()
        if self.state != 'posted' or self.move_type != 'out_invoice':
            self.check_access('read')
            raise UserError(_('Only posted customer invoices can be sent by WhatsApp.'))
        conversations = self._qing_whatsapp_invoice_recipients()
        if not conversations:
            raise UserError(_('Link this customer to a WhatsApp conversation you can send from before sending the invoice.'))
        conversation = conversations[:1]
        self._qing_check_invoice_recipient(conversation)
        wizard = self.env['qing.whatsapp.compose'].create({
            'invoice_id': self.id, 'account_id': conversation.account_id.id,
            'conversation_id': conversation.id, 'number': conversation.number,
            'partner_id': self.partner_id.id, 'kind': 'document',
        })
        wizard._prepare_invoice_preview()
        return {
            'type': 'ir.actions.act_window', 'name': _('Send Invoice via WhatsApp'), 'res_model': wizard._name,
            'res_id': wizard.id, 'views': [(False, 'form')], 'target': 'new',
            'context': {'qing_whatsapp_stay': True},
        }
