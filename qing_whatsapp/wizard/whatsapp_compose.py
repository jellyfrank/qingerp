import json
import re
import secrets

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

from ..models.whatsapp_conversation import CHAT_ACTION_TAG

COMPOSE_KINDS = [(v, v.title()) for v in ('text', 'template', 'image', 'document', 'audio', 'video')]


class WhatsappCompose(models.TransientModel):
    _name = 'qing.whatsapp.compose'

    _description = 'Send WhatsApp Message'

    def _template_parameters(self):
        self.ensure_one()
        definitions = json.loads(self.template_id.components_json or '[]')
        components = []
        values = (self.parameter_values or '').splitlines()
        for definition in definitions:
            section = definition.get('type', '').upper()
            if section == 'BUTTONS':
                urls = iter((self.button_values or '').splitlines())
                for index, button in enumerate(definition.get('buttons', [])):
                    if button.get('type') == 'URL' and '{{' in button.get('url', ''):
                        value = next(urls, None)
                        if not value:
                            raise ValidationError(_('Provide a value for each dynamic URL button.'))
                        components.append({'type': 'button', 'sub_type': 'url', 'index': str(index),
                            'parameters': [{'type': 'text', 'text': value}]})
                continue
            if section not in {'BODY', 'HEADER'}:
                continue
            slots = sorted(set(re.findall(r'\{\{(\d+)\}\}', definition.get('text', ''))), key=int)
            if section == 'HEADER' and definition.get('format', 'TEXT') != 'TEXT':
                if definition.get('format') not in {'IMAGE', 'DOCUMENT', 'VIDEO'} or not self.attachment_id:
                    raise ValidationError(_('Select the media attachment required by this template.'))
                continue
            if not slots:
                continue
            parameters = values if section == 'BODY' else [self.header_value or '']
            if len(parameters) != len(slots) or any(not value for value in parameters):
                raise ValidationError(_('Provide one value per template placeholder, in numeric order.'))
            components.append({'type': section.lower(), 'parameters': [{'type': 'text', 'text': value} for value in parameters]})
        return components

    def _after_enqueue(self, message):
        """Private business integration hook inside the enqueue transaction."""
        return None

    @api.depends('conversation_id', 'account_id', 'number')
    def _compute_needs_template(self):
        """WhatsApp delivers free-form messages only for 24 hours after the customer last wrote."""
        Conversation = self.env['qing.whatsapp.conversation']
        for wizard in self:
            conversation = wizard.conversation_id
            if not conversation:
                try:
                    number = Conversation._normalize_number(wizard.number) if wizard.number else False
                except ValidationError:
                    number = False
                if not number or not wizard.account_id:
                    wizard.needs_template = False
                    continue
                conversation = Conversation._find_identity(wizard.account_id, number, False)
            wizard.needs_template = not (conversation and conversation._window_open())

    def _resolve_recipient(self):
        self.ensure_one()
        self.account_id._assert_operator()
        if self.conversation_id:
            self.conversation_id._check_sender()
            if self.conversation_id.account_id != self.account_id:
                raise ValidationError(_('The conversation belongs to another account.'))
            return self.conversation_id
        if not self.number:
            raise ValidationError(_('Enter the customer phone number with country code.'))
        Conversation = self.env['qing.whatsapp.conversation']
        return Conversation._find_or_create(self.account_id, self.number, self.partner_id)

    def _authorization_number(self):
        self.ensure_one()
        self.account_id._assert_operator()
        Conversation = self.env['qing.whatsapp.conversation']
        number = Conversation._normalize_number(self.number)
        if self.conversation_id:
            self.conversation_id._check_sender()
            if (self.conversation_id.account_id != self.account_id
                    or self.conversation_id.number != number):
                raise ValidationError(_('The phone number must match the selected conversation.'))
        return number

    def _authorization_purpose(self):
        return 'marketing' if self.template_id.category == 'MARKETING' else 'service'

    def _requires_first_contact_authorization(self, conversation):
        return not conversation.last_customer_at

    def _check_first_contact_authorization(self, conversation):
        if self.kind != 'template' or not self.template_id:
            return
        if not self._requires_first_contact_authorization(conversation):
            return
        self.template_id.check_access('read')
        purpose = self._authorization_purpose()
        consent = self.env['qing.whatsapp.consent']._latest_for(conversation, purpose)
        if consent.state != 'granted':
            raise UserError(_('Record the customer’s authorization for this message purpose before sending the first template.'))

    account_id = fields.Many2one('qing.whatsapp.account', required=True)

    attachment_id = fields.Many2one('ir.attachment')

    body = fields.Text()

    button_values = fields.Text(string='Dynamic URL values', help='One URL suffix per dynamic button, in button order.')

    conversation_id = fields.Many2one('qing.whatsapp.conversation')

    header_value = fields.Char(string='Header value')

    kind = fields.Selection(COMPOSE_KINDS, default='text', required=True)

    needs_template = fields.Boolean(compute='_compute_needs_template')

    number = fields.Char()

    parameter_values = fields.Text(string='Template values', help='One value per line, in placeholder number order.')

    partner_id = fields.Many2one('res.partner')

    request_key = fields.Char(default=lambda self: secrets.token_hex(24), readonly=True)

    template_id = fields.Many2one('qing.whatsapp.template')

    upload_data = fields.Binary(string='Upload attachment', attachment=False)

    upload_name = fields.Char(string='Filename')

    def action_open_authorization(self):
        self.ensure_one()
        self.check_access('read')
        wizard = self.env['qing.whatsapp.compose.authorization'].create({
            'compose_id': self.id,
            'purpose': self._authorization_purpose(),
        })
        view = self.env.ref('qing_whatsapp.view_qing_whatsapp_compose_authorization_form')
        return {
            'type': 'ir.actions.act_window',
            'name': _('Record Customer Authorization'),
            'res_model': wizard._name,
            'res_id': wizard.id,
            'views': [(view.id, 'form')],
            'target': 'new',
        }

    def action_send(self):
        self.ensure_one()
        conversation = self._resolve_recipient()
        self._check_first_contact_authorization(conversation)
        if self.upload_data and not self.attachment_id:
            self.attachment_id = self.env['ir.attachment'].create({
                'name': self.upload_name or 'attachment', 'raw': self.upload_data,
                'res_model': self._name, 'res_id': self.id})
        if self.kind == 'text' and (not self.body or len(self.body) > 4096):
            raise ValidationError(_('Enter text up to 4096 characters.'))
        if self.kind in {'image', 'document', 'audio', 'video'} and not self.attachment_id:
            raise ValidationError(_('Select an attachment.'))
        if self.kind in {'image', 'document', 'video'} and len(self.body or '') > 1024:
            raise ValidationError(_('Media captions must not exceed 1024 characters.'))
        try:
            content = self._template_parameters() if self.kind == 'template' else {'body': self.body or ''}
        except ValueError as exc:
            raise ValidationError(_('Invalid JSON parameters.')) from exc
        if self.kind in {'image', 'document', 'video'}:
            content = {'caption': self.body or ''}
        message = self.env['qing.whatsapp.message']._enqueue(conversation, self.kind, content,
            request_key=self.request_key, template=self.template_id if self.kind == 'template' else None,
            attachment=self.attachment_id if self.kind in {'template', 'image', 'document', 'audio', 'video'} else None)
        self._after_enqueue(message)
        if self.env.context.get('qing_whatsapp_stay'):
            close = {'type': 'ir.actions.act_window_close'}
            # A composer for a known conversation can return to the page that opened it.
            if self.conversation_id or self.env.user not in conversation._discuss_operators():
                return close
            return {'type': 'ir.actions.client', 'tag': CHAT_ACTION_TAG,
                    'params': {'channel_id': conversation._chat_channel().id, 'next': close}}
        return {'type': 'ir.actions.act_window', 'res_model': conversation._name,
                'res_id': conversation.id, 'view_mode': 'form', 'target': 'current'}
