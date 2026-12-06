from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

from ..models.whatsapp_consent import CONSENT_PURPOSES


class WhatsappComposeAuthorization(models.TransientModel):
    _name = 'qing.whatsapp.compose.authorization'
    _description = 'Record WhatsApp Customer Authorization'

    def _compose_action(self):
        self.ensure_one()
        self.check_access('read')
        self.compose_id.check_access('read')
        view = self.env.ref('qing_whatsapp.view_qing_whatsapp_compose_form')
        return {
            'type': 'ir.actions.act_window',
            'name': _('Send WhatsApp'),
            'res_model': self.compose_id._name,
            'res_id': self.compose_id.id,
            'views': [(view.id, 'form')],
            'target': 'new',
        }

    account_id = fields.Many2one('qing.whatsapp.account', readonly=True, required=True)

    compose_id = fields.Many2one('qing.whatsapp.compose', readonly=True, required=True, ondelete='cascade')

    evidence = fields.Char()

    number = fields.Char(string='Customer number', readonly=True, required=True)

    purpose = fields.Selection(CONSENT_PURPOSES, string='Message purpose', required=True, default='service')

    recorded = fields.Boolean(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.user.has_group('qing_whatsapp.group_manager'):
            raise AccessError(_('Only WhatsApp managers may record customer authorization.'))
        values = []
        Compose = self.env['qing.whatsapp.compose']
        for vals in vals_list:
            compose = Compose.browse(vals.get('compose_id')).exists()
            if not compose:
                raise ValidationError(_('Open the authorization form from a WhatsApp message.'))
            compose.check_access('read')
            number = compose._authorization_number()
            values.append(dict(vals, account_id=compose.account_id.id, number='+' + number, recorded=False))
        return super().create(values)

    def action_back_to_message(self):
        return self._compose_action()

    def action_record_authorization(self):
        self.ensure_one()
        self.check_access('write')
        if not self.env.user.has_group('qing_whatsapp.group_manager'):
            raise AccessError(_('Only WhatsApp managers may record customer authorization.'))
        action = self._compose_action()
        if self.recorded:
            return action
        evidence = (self.evidence or '').strip()
        if not evidence:
            raise ValidationError(_('Enter the source or reference for the customer’s authorization.'))
        compose = self.compose_id
        if self.account_id != compose.account_id or self.number != '+' + compose._authorization_number():
            raise ValidationError(_('The recipient changed. Return to the message and open a new authorization form.'))
        conversation = compose._resolve_recipient()
        Consent = self.env['qing.whatsapp.consent']
        latest = Consent._latest_for(conversation, self.purpose)
        if latest.state != 'granted' or latest.evidence != evidence:
            Consent.create({
                'conversation_id': conversation.id,
                'purpose': self.purpose,
                'state': 'granted',
                'evidence': evidence,
            })
        self.recorded = True
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'message': _('Customer authorization recorded.'), 'type': 'success', 'next': action},
        }
