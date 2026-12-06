from datetime import datetime, timedelta
import re

import phonenumbers
from psycopg2 import IntegrityError

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

# Client action that opens a conversation's chat window beside the page the user is on.
CHAT_ACTION_TAG = 'qing_whatsapp.open_chat'
CONVERSATION_STATES = [('open', 'Open'), ('closed', 'Closed')]
# Business-scoped user IDs look like US.13491208655302741918; parent IDs add a segment.
USER_UID_PATTERN = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{2,127}')


class WhatsappConversation(models.Model):
    _name = 'qing.whatsapp.conversation'

    _description = 'WhatsApp Conversation'

    _inherit = ['mail.thread', 'mail.activity.mixin']

    _check_company_auto = True

    _order = 'write_date desc'

    _identity_unique = models.Constraint('unique(account_id, number)', 'This conversation already exists.')

    _user_unique = models.Constraint('unique(account_id, user_uid)', 'This WhatsApp user already has a conversation.')

    @api.model
    def _normalize_number(self, number):
        try:
            value = phonenumbers.parse('+' + (number or '').lstrip('+'), None)
            if not phonenumbers.is_valid_number(value):
                raise ValueError()
            return phonenumbers.format_number(value, phonenumbers.PhoneNumberFormat.E164).lstrip('+')
        except (ValueError, phonenumbers.NumberParseException) as exc:
            raise ValidationError(_('Enter a valid international phone number with country code.')) from exc

    @api.model
    def _normalize_user_uid(self, value):
        """Return a WhatsApp business-scoped user ID (BSUID), or False when absent or malformed."""
        value = (value or '').strip() if isinstance(value, str) else ''
        return value if USER_UID_PATTERN.fullmatch(value) else False

    @api.model
    def _find_identity(self, account, number, user_uid):
        Conversation = self.sudo()
        if user_uid:
            conversation = Conversation.search([('account_id', '=', account.id), ('user_uid', '=', user_uid)], limit=1)
            if conversation:
                return conversation
        if number:
            return Conversation.search([('account_id', '=', account.id), ('number', '=', number)], limit=1)
        return Conversation

    def _complete_identity(self, number, user_uid):
        """Record a phone number or user ID that a customer's later message reveals."""
        self.ensure_one()
        values = {}
        if user_uid and not self.user_uid:
            values['user_uid'] = user_uid
        if number and not self.number and not self.sudo().search_count(
                [('account_id', '=', self.account_id.id), ('number', '=', number)], limit=1):
            values['number'] = number
            if self.name == self.user_uid:
                values['name'] = number
        if values:
            self.sudo().write(values)

    @api.model
    def _find_or_create(self, account, number=None, partner=None, user_uid=None):
        """Return the account's conversation with a phone number or a business-scoped user ID.

        Customers who adopt a WhatsApp username may arrive with the user ID only.
        """
        number = self._normalize_number(number) if number else False
        user_uid = self._normalize_user_uid(user_uid)
        if not number and not user_uid:
            raise ValidationError(_('A phone number or WhatsApp user ID is required.'))
        conversation = self._find_identity(account, number, user_uid)
        if conversation:
            conversation._complete_identity(number, user_uid)
            return conversation
        values = {'account_id': account.id, 'number': number, 'user_uid': user_uid, 'name': number or user_uid}
        if partner:
            partner.check_access('read')
            if partner.company_id and partner.company_id != account.company_id:
                raise AccessError(_('The contact belongs to another company.'))
            values['partner_id'] = partner.id
        try:
            with self.env.cr.savepoint():
                return self.sudo().create(values)
        except IntegrityError:
            return self._find_identity(account, number, user_uid)

    @api.model
    def _apply_identity_change(self, account, system):
        """Follow a customer's new user ID after a user_changed_number or user_changed_user_id message."""
        if not isinstance(system, dict) or system.get('type') not in {'user_changed_number', 'user_changed_user_id'}:
            return
        previous = self._normalize_user_uid(system.get('previous_user_id'))
        current = self._normalize_user_uid(system.get('user_id'))
        if not previous or not current or previous == current:
            return
        Conversation = self.sudo()
        conversation = Conversation.search([('account_id', '=', account.id), ('user_uid', '=', previous)], limit=1)
        if not conversation or Conversation.search_count(
                [('account_id', '=', account.id), ('user_uid', '=', current)], limit=1):
            return
        values = {'user_uid': current}
        try:
            number = self._normalize_number(system['wa_id']) if system.get('wa_id') else False
        except ValidationError:
            number = False
        if number and number != conversation.number and not Conversation.search_count(
                [('account_id', '=', account.id), ('number', '=', number)], limit=1):
            values['number'] = number
        conversation.write(values)
        conversation.message_post(body=_('The customer changed their WhatsApp number or user ID.'),
                                  subtype_xmlid='mail.mt_note')

    def _recipient_values(self):
        """Address a message by phone number, or by user ID when the number is hidden."""
        self.ensure_one()
        return {'to': self.number} if self.number else {'recipient': self.user_uid}

    def _queue_commerce_message(self, interactive, request_key, purpose='service'):
        """Private shop-adapter API. The normal permission, window, consent and outbox rules apply."""
        self._check_sender()
        if not isinstance(interactive, dict) or interactive.get('type') not in {
            'product', 'product_list', 'catalog_message', 'flow', 'cta_url', 'button', 'list'
        }:
            raise ValidationError(_('Unsupported commerce interaction.'))
        return self.env['qing.whatsapp.message']._enqueue(
            self, 'interactive', interactive, request_key=request_key, purpose=purpose)

    @api.depends('last_customer_at')
    def _compute_window(self):
        now = fields.Datetime.now()
        for conversation in self:
            conversation.window_until = (conversation.last_customer_at + timedelta(hours=24)
                                         if conversation.last_customer_at else False)
            conversation.window_open = bool(conversation.window_until and conversation.window_until > now)

    def _compute_whatsapp_message_count(self):
        Message = self.env['qing.whatsapp.message']
        domain = [('conversation_id', 'in', self.ids)]
        counts = {conversation.id: count for conversation, count in Message._read_group(domain, ['conversation_id'], ['__count'])}
        for conversation in self:
            conversation.whatsapp_message_count = counts.get(conversation.id, 0)

    def _check_sender(self):
        self.ensure_one()
        self.check_access('read')
        self.account_id._assert_operator()

    @api.constrains('number', 'user_uid')
    def _check_identity(self):
        if any(not conversation.number and not conversation.user_uid for conversation in self):
            raise ValidationError(_('A conversation needs a phone number or a WhatsApp user ID.'))

    @api.constrains('owner_id', 'partner_id', 'account_id')
    def _check_links(self):
        for conversation in self:
            if conversation.owner_id and conversation.owner_id not in conversation.account_id.operator_ids:
                raise ValidationError(_('The owner must be an account operator.'))
            if conversation.partner_id.company_id and conversation.partner_id.company_id != conversation.company_id:
                raise ValidationError(_('The contact belongs to another company.'))

    def _discuss_operators(self):
        self.ensure_one()
        account = self.sudo().account_id
        return account.operator_ids.filtered(lambda u: u.active and not u.share
            and account.active and account.company_id in u.company_ids
            and u.has_group('qing_whatsapp.group_user'))

    def _sync_discuss_members(self):
        for conversation in self.sudo():
            channel = conversation.discuss_channel_id
            if not channel:
                continue
            partners = conversation._discuss_operators().partner_id
            members = channel.channel_member_ids
            (members.filtered(lambda m: m.partner_id not in partners)).unlink()
            for partner in partners - members.exists().partner_id:
                self.env['discuss.channel.member'].sudo().create({'channel_id': channel.id, 'partner_id': partner.id})

    def _discuss_name(self):
        self.ensure_one()
        return 'WhatsApp · %s' % (self.partner_id.name or self.number or self.name)

    def _ensure_discuss_channel(self):
        self.ensure_one()
        self.env.cr.execute('SELECT id FROM qing_whatsapp_conversation WHERE id=%s FOR UPDATE', [self.id])
        self.invalidate_recordset(['discuss_channel_id'])
        if not self.discuss_channel_id:
            DiscussChannel = self.env['discuss.channel'].sudo()
            channel = DiscussChannel.with_context(install_mode=True).create({
                'name': self._discuss_name(),
                'channel_type': 'group', 'qing_conversation_id': self.id,
                'image_128': DiscussChannel._qing_whatsapp_avatar(),
                'description': _('Messages sent here are delivered to the WhatsApp customer. Use the conversation form for internal notes.'),
                'channel_member_ids': [(0, 0, {'partner_id': p.id}) for p in self._discuss_operators().partner_id]})
            self.sudo().write({'discuss_channel_id': channel.id})
        self._sync_discuss_members()
        return self.discuss_channel_id

    def _attribute_customer_messages(self):
        """Credit the customer's messages that arrived before the contact was linked to that contact."""
        Message = self.env['qing.whatsapp.message'].sudo()
        for conversation in self.sudo().filtered('partner_id'):
            messages = Message.search([('conversation_id', '=', conversation.id), ('direction', '=', 'in')])
            posts = (messages.mail_message_id | messages.discuss_message_id).filtered(lambda post: not post.author_id)
            posts.write({'author_id': conversation.partner_id.id})

    def _window_open(self):
        """Whether WhatsApp still delivers free-form messages: the customer wrote in the last 24 hours."""
        self.ensure_one()
        return bool(self.window_until and self.window_until > fields.Datetime.now())

    def _chat_channel(self):
        """The chat of this conversation, caught up with its stored messages, for an operator of the account."""
        self.ensure_one()
        self._check_sender()
        if self.env.user not in self._discuss_operators():
            raise AccessError(_('Assign yourself as an account operator to use its chat.'))
        channel = self._ensure_discuss_channel()
        domain = [('conversation_id', '=', self.id), ('discuss_message_id', '=', False)]
        for message in self.env['qing.whatsapp.message'].sudo().search(domain, order='id'):
            message.discuss_message_id = channel._qing_post_message(message)
        return channel

    def _link_partner(self, partner):
        """Attach the contact to a conversation the customer started before we knew who they were."""
        self.ensure_one()
        if not (partner and not self.partner_id and self.has_access('write')
                and (not partner.company_id or partner.company_id == self.company_id)):
            return False
        self.partner_id = partner
        return True

    def _chat_action(self):
        """Talk to the customer without leaving the page the user is on.

        The chat window opens beside the page. Outside the 24-hour service window the composer follows,
        set to an approved template. Managers who are not operators of the account get the composer only.
        """
        self.ensure_one()
        self._check_sender()
        can_chat = self.env.user in self._discuss_operators()
        compose = False
        if not can_chat or not self._window_open():
            compose = self.action_compose()
            if not self._window_open():
                compose['context']['default_kind'] = 'template'
        if not can_chat:
            return compose
        return {'type': 'ir.actions.client', 'tag': CHAT_ACTION_TAG,
                'params': {'channel_id': self._chat_channel().id, 'next': compose}}

    @api.model
    def _first_message_action(self, account, number, partner):
        """Composer for a customer without a conversation yet: WhatsApp requires an approved template first."""
        context = {'default_account_id': account.id, 'default_number': '+' + number,
                   'default_kind': 'template', 'qing_whatsapp_stay': True}
        if partner and (not partner.company_id or partner.company_id == account.company_id):
            context['default_partner_id'] = partner.id
        return {'type': 'ir.actions.act_window', 'res_model': 'qing.whatsapp.compose', 'view_mode': 'form',
                'views': [(False, 'form')], 'target': 'new', 'name': _('Send WhatsApp'), 'context': context}

    discuss_channel_id = fields.Many2one('discuss.channel', readonly=True, copy=False, ondelete='set null')

    account_id = fields.Many2one('qing.whatsapp.account', required=True, ondelete='restrict', index=True)

    company_id = fields.Many2one(related='account_id.company_id', store=True, index=True)

    last_customer_at = fields.Datetime(readonly=True)

    name = fields.Char(required=True)

    number = fields.Char(readonly=True, index=True)

    owner_id = fields.Many2one('res.users', tracking=True)

    partner_id = fields.Many2one('res.partner', tracking=True)

    state = fields.Selection(CONVERSATION_STATES, default='open', required=True, tracking=True)

    user_uid = fields.Char(string='WhatsApp User ID', readonly=True, index=True, copy=False)

    whatsapp_message_count = fields.Integer(string='Messages', compute='_compute_whatsapp_message_count')

    whatsapp_message_ids = fields.One2many('qing.whatsapp.message', 'conversation_id')

    window_open = fields.Boolean(string='Can reply', compute='_compute_window')

    window_until = fields.Datetime(compute='_compute_window')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise AccessError(_("Start a conversation with the WhatsApp button next to a contact's phone number."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if set(vals) - {'name', 'owner_id', 'state', 'partner_id'}:
                raise AccessError(_('Conversation identity and window are managed by the service.'))
            for conversation in self:
                conversation._check_sender()
        result = super().write(vals)
        if 'partner_id' in vals:
            # The chat is titled after the customer once we know who they are.
            for conversation in self.sudo().filtered('discuss_channel_id'):
                conversation.discuss_channel_id.name = conversation._discuss_name()
            self._attribute_customer_messages()
        return result

    def action_compose(self):
        self._check_sender()
        # The web client runs this action as returned when it is not the result of a form button.
        return {'type': 'ir.actions.act_window', 'res_model': 'qing.whatsapp.compose',
                'view_mode': 'form', 'views': [(False, 'form')], 'target': 'new', 'name': _('Send WhatsApp'),
                'context': {'default_conversation_id': self.id, 'default_account_id': self.account_id.id,
                            'default_number': self.number, 'default_partner_id': self.partner_id.id,
                            'qing_whatsapp_stay': True}}

    def action_view_messages(self):
        """Smart button: the messages of this conversation."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('qing_whatsapp.action_messages')
        action.update({'domain': [('conversation_id', '=', self.id)], 'context': {'create': False}})
        return action

    def action_open_discuss(self):
        channel = self._chat_channel()
        return {'type': 'ir.actions.client', 'tag': 'mail.action_discuss',
                'params': {'active_id': 'discuss.channel_%s' % channel.id}}

    @api.model
    def action_open_for_record(self, res_model, res_id, field_name):
        """WhatsApp button of a phone field: talk to the number stored in that field of a record.

        Returns the chat window when the customer wrote in the last 24 hours, and otherwise the composer
        for an approved template, with the chat window behind it when a conversation already exists.
        """
        accounts = self.env['qing.whatsapp.account']._operated_by_user()
        if not accounts:
            raise UserError(_('No WhatsApp account is assigned to you in the selected companies.'))
        record = self.env[res_model].browse(res_id).exists() if res_model in self.env and isinstance(res_id, int) else None
        field = record._fields.get(field_name) if record else None
        if not field or field.type != 'char':
            raise ValidationError(_('This record cannot be contacted by WhatsApp.'))
        record.check_access('read')
        number = self._normalize_number(record._phone_format(fname=field_name) or record[field_name])
        partner = self.env['res.partner']
        if res_model == 'res.partner':
            partner = record
        elif getattr(record._fields.get('partner_id'), 'comodel_name', None) == 'res.partner':
            partner = record.partner_id
        conversations = self.search([('account_id', 'in', accounts.ids), ('number', '=', number)])
        if not conversations:
            account = accounts.filtered(lambda account: account.company_id == self.env.company)[:1] or accounts[:1]
            return self._first_message_action(account, number, partner)
        # With several business numbers, continue where the customer wrote last.
        conversation = conversations.sorted(lambda item: (item.last_customer_at or datetime.min, item.id))[-1]
        linked = conversation._link_partner(partner)
        action = conversation._chat_action()
        if linked and action.get('tag') == CHAT_ACTION_TAG:
            # The form shows the contact's WhatsApp button once it has a conversation.
            action['params']['reload'] = True
        return action
