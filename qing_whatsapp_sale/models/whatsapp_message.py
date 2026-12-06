from odoo import fields, models, _
from odoo.exceptions import AccessError


class WhatsappMessage(models.Model):
    _inherit = 'qing.whatsapp.message'

    def _preflight(self):
        super()._preflight()
        if self.invoice_id:
            sender_context = {'allowed_company_ids': self.company_id.ids}
            invoice = self.invoice_id.with_user(self.sender_id).with_context(**sender_context)
            conversation = self.conversation_id.with_user(self.sender_id).with_context(**sender_context)
            invoice._qing_check_invoice_recipient(conversation)
        if self.sale_order_id:
            order = self.sale_order_id.with_user(self.sender_id)
            conversation = self.conversation_id.with_user(self.sender_id)
            if order.company_id != self.company_id or conversation not in order._qing_whatsapp_recipients():
                raise AccessError(_('The quotation company or recipient changed. Queue a new message.'))
            order._qing_check_send(conversation)

    invoice_id = fields.Many2one('account.move', readonly=True, ondelete='restrict', index=True)

    sale_order_id = fields.Many2one('sale.order', readonly=True, ondelete='restrict', index=True)
