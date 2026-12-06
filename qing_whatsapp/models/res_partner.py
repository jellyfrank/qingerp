from odoo import fields, models, _


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _qing_whatsapp_family(self):
        """These contacts with the people and addresses below them, archived ones included."""
        return self.with_context(active_test=False).search_fetch([('id', 'child_of', self.ids)], ['parent_id'])

    def _compute_qing_whatsapp_conversation_count(self):
        self.qing_whatsapp_conversation_count = 0
        if not self.env.user.has_group('qing_whatsapp.group_user'):
            return
        # A company's conversations are usually held with the people who work there.
        Conversation = self.env['qing.whatsapp.conversation']
        domain = [('partner_id', 'in', self._qing_whatsapp_family().ids)]
        own_ids = set(self._ids)
        for partner, count in Conversation._read_group(domain, ['partner_id'], ['__count']):
            while partner:
                if partner.id in own_ids:
                    partner.qing_whatsapp_conversation_count += count
                partner = partner.parent_id

    qing_whatsapp_conversation_count = fields.Integer(
        string='WhatsApp Conversations', compute='_compute_qing_whatsapp_conversation_count',
        groups='qing_whatsapp.group_user')

    qing_whatsapp_conversation_ids = fields.One2many(
        'qing.whatsapp.conversation', 'partner_id', string='WhatsApp Conversation Records',
        groups='qing_whatsapp.group_user')

    def action_qing_whatsapp(self):
        """Stat button: talk in this contact's WhatsApp conversation, or pick one when there are several."""
        self.ensure_one()
        Conversation = self.env['qing.whatsapp.conversation']
        domain = [('partner_id', 'in', self._qing_whatsapp_family().ids)]
        conversations = Conversation.search(domain)
        if len(conversations) == 1:
            return conversations._chat_action()
        return {'type': 'ir.actions.act_window', 'name': _('WhatsApp Conversations'),
                'res_model': Conversation._name, 'view_mode': 'list,form',
                'views': [(False, 'list'), (False, 'form')],
                'domain': [('id', 'in', conversations.ids)]}
