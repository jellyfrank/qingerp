from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, tagged
from odoo.tests.common import TransactionCase, new_test_user

from ..models.whatsapp_conversation import CHAT_ACTION_TAG

NUMBER = '34611000987'


class ContactChatCommon:
    @classmethod
    def _setup_contact_chat(cls):
        cls.operator = new_test_user(cls.env, login='contact_operator', groups='qing_whatsapp.group_user')
        cls.manager = new_test_user(cls.env, login='contact_manager', groups='qing_whatsapp.group_manager')
        cls.outsider = new_test_user(cls.env, login='contact_outsider', groups='base.group_user')
        cls.account = cls.env['qing.whatsapp.account'].create({
            'name': 'Contact account', 'phone_uid': '7654321', 'waba_uid': '7654321',
            'operator_ids': [(6, 0, cls.operator.ids)]})
        cls.customer = cls.env['res.partner'].create({
            'name': 'Costa Norte SL', 'is_company': True, 'phone': '+34 611 000 987'})


class TestContactChat(ContactChatCommon, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_contact_chat()
        cls.Conversation = cls.env['qing.whatsapp.conversation']

    def _click(self, user=None, record=None, field='phone'):
        record = record or self.customer
        return self.Conversation.with_user(user or self.operator).action_open_for_record(record._name, record.id, field)

    def _conversation(self, wrote_ago=timedelta(minutes=5)):
        conversation = self.Conversation._find_or_create(self.account, NUMBER)
        conversation.last_customer_at = fields.Datetime.now() - wrote_ago
        return conversation

    def test_first_contact_needs_an_approved_template(self):
        action = self._click()
        self.assertEqual((action['res_model'], action['target']), ('qing.whatsapp.compose', 'new'))
        self.assertEqual(action['context'], {
            'default_account_id': self.account.id, 'default_number': '+' + NUMBER, 'default_kind': 'template',
            'default_partner_id': self.customer.id, 'qing_whatsapp_stay': True})
        domain = [('account_id', '=', self.account.id), ('number', '=', NUMBER)]
        self.assertFalse(self.Conversation.search(domain), 'Nothing is created before a message is sent')

    def test_recent_customer_message_opens_the_chat(self):
        conversation = self._conversation()
        channel = conversation._ensure_discuss_channel()
        self.assertEqual(channel.name, 'WhatsApp · %s' % NUMBER)
        action = self._click()
        self.assertEqual(action, {'type': 'ir.actions.client', 'tag': CHAT_ACTION_TAG,
                                  'params': {'channel_id': channel.id, 'next': False, 'reload': True}})
        self.assertEqual(conversation.partner_id, self.customer, 'The contact is linked to the conversation it started')
        self.assertEqual(channel.name, 'WhatsApp · Costa Norte SL')
        self.assertNotIn('reload', self._click()['params'])

    def test_closed_window_adds_the_template_composer(self):
        conversation = self._conversation(wrote_ago=timedelta(days=2))
        action = self._click()
        self.assertEqual(action['tag'], CHAT_ACTION_TAG)
        self.assertEqual(action['params']['channel_id'], conversation.discuss_channel_id.id)
        composer = action['params']['next']
        self.assertEqual(composer['res_model'], 'qing.whatsapp.compose')
        self.assertEqual(composer['context']['default_conversation_id'], conversation.id)
        self.assertEqual(composer['context']['default_partner_id'], self.customer.id)
        self.assertEqual(composer['context']['default_kind'], 'template')
        self.assertTrue(composer['context']['qing_whatsapp_stay'])

    def test_manager_outside_the_account_gets_the_composer(self):
        conversation = self._conversation()
        action = self._click(user=self.manager)
        self.assertEqual(action['res_model'], 'qing.whatsapp.compose')
        self.assertNotIn('default_kind', action['context'], 'Free text is allowed while the window is open')
        self.assertFalse(conversation.partner_id, 'A manager who cannot edit conversations does not link the contact')

    def test_several_numbers_continue_where_the_customer_wrote_last(self):
        self._conversation(wrote_ago=timedelta(hours=30))
        other = self.env['qing.whatsapp.account'].create({
            'name': 'Second number', 'phone_uid': '7654322', 'waba_uid': '7654321',
            'operator_ids': [(6, 0, self.operator.ids)]})
        latest = self.Conversation._find_or_create(other, NUMBER)
        latest.last_customer_at = fields.Datetime.now()
        self.assertEqual(self._click()['params']['channel_id'], latest.discuss_channel_id.id)

    def test_people_without_an_account_are_refused(self):
        Account = self.env['qing.whatsapp.account']
        self.assertEqual(Account.with_user(self.operator)._operated_by_user(), self.account)
        self.assertIn(self.account, Account.with_user(self.manager)._operated_by_user())
        self.assertFalse(Account.with_user(self.outsider)._operated_by_user())
        with self.assertRaises(UserError):
            self._click(user=self.outsider)
        self.account.active = False
        self.assertFalse(Account.with_user(self.operator)._operated_by_user())
        with self.assertRaises(UserError):
            self._click()

    def test_number_needs_a_country_code(self):
        self.customer.write({'phone': '611 000 987', 'country_id': False})
        with self.assertRaises(ValidationError):
            self._click()
        with self.assertRaises(ValidationError):
            self._click(field='name')
        with self.assertRaises(ValidationError):
            self._click(field='no_such_field')

    def test_country_of_the_contact_completes_a_local_number(self):
        self.customer.write({'phone': '611 000 987', 'country_id': self.env.ref('base.es').id})
        self.assertEqual(self._click()['context']['default_number'], '+' + NUMBER)

    def test_contact_button_counts_conversations_of_its_people(self):
        Partner = self.env['res.partner'].with_user(self.operator)
        self.assertEqual(Partner.browse(self.customer.id).qing_whatsapp_conversation_count, 0)
        buyer = self.env['res.partner'].create({'name': 'Ana Buyer', 'parent_id': self.customer.id})
        conversation = self._conversation()
        conversation.partner_id = buyer
        self.env.invalidate_all()
        self.assertEqual(Partner.browse(self.customer.id).qing_whatsapp_conversation_count, 1)
        self.assertEqual(Partner.browse(buyer.id).qing_whatsapp_conversation_count, 1)
        action = Partner.browse(self.customer.id).action_qing_whatsapp()
        self.assertEqual(action['params']['channel_id'], conversation.discuss_channel_id.id)

        hidden = self.Conversation._find_or_create(self.account, user_uid='ES.1234567890')
        hidden.partner_id = self.customer
        self.env.invalidate_all()
        self.assertEqual(Partner.browse(self.customer.id).qing_whatsapp_conversation_count, 2)
        action = Partner.browse(self.customer.id).action_qing_whatsapp()
        self.assertEqual(action['res_model'], 'qing.whatsapp.conversation')
        self.assertEqual(set(action['domain'][0][2]), set((hidden | conversation).ids))

    def test_contact_form_shows_the_button_to_operators_only(self):
        Partner = self.env['res.partner']
        view = self.env.ref('base.view_partner_form')
        self.assertIn('action_qing_whatsapp', Partner.with_user(self.operator).get_view(view.id, 'form')['arch'])
        self.assertNotIn('action_qing_whatsapp', Partner.with_user(self.outsider).get_view(view.id, 'form')['arch'])

    def test_composer_stays_beside_the_contact(self):
        conversation = self._conversation()
        Compose = self.env['qing.whatsapp.compose'].with_user(self.operator)
        values = {'account_id': self.account.id, 'conversation_id': conversation.id, 'kind': 'text', 'body': 'Hello'}
        wizard = Compose.with_context(qing_whatsapp_stay=True).create(values)
        self.assertFalse(wizard.needs_template)
        self.assertEqual(wizard.action_send(), {'type': 'ir.actions.act_window_close'})
        action = conversation.with_user(self.operator).action_compose()
        conversation_wizard = Compose.with_context(action['context']).create(dict(values, body='From the conversation'))
        self.assertEqual(conversation_wizard.action_send(), {'type': 'ir.actions.act_window_close'})
        number_wizard = Compose.with_context(qing_whatsapp_stay=True).create(dict(
            values, conversation_id=False, number=conversation.number, body='From the phone number'))
        self.assertEqual(number_wizard.action_send(), {
            'type': 'ir.actions.client', 'tag': CHAT_ACTION_TAG,
            'params': {'channel_id': conversation.discuss_channel_id.id, 'next': {'type': 'ir.actions.act_window_close'}}})
        self.assertEqual(Compose.create(dict(values, body='Again')).action_send()['res_model'], conversation._name)
        manager_wizard = self.env['qing.whatsapp.compose'].with_user(self.manager).with_context(
            qing_whatsapp_stay=True).create(dict(values, body='From the manager'))
        self.assertEqual(manager_wizard.action_send(), {'type': 'ir.actions.act_window_close'})

    def test_composer_explains_the_service_window(self):
        Compose = self.env['qing.whatsapp.compose'].with_user(self.operator)
        new = Compose.create({'account_id': self.account.id, 'number': '+' + NUMBER})
        self.assertTrue(new.needs_template, 'A customer who never wrote needs a template')
        self.assertFalse(Compose.create({'account_id': self.account.id}).needs_template)
        self.assertFalse(Compose.create({'account_id': self.account.id, 'number': '12'}).needs_template)
        conversation = self._conversation()
        new.invalidate_recordset()
        self.assertFalse(new.needs_template, 'The number is matched to its open conversation')
        conversation.last_customer_at = fields.Datetime.now() - timedelta(days=3)
        late = Compose.create({'account_id': self.account.id, 'conversation_id': conversation.id})
        self.assertTrue(late.needs_template)

    def test_chats_start_from_contacts_not_a_menu(self):
        """The WhatsApp app has no separate composer menu: contacts and chat windows cover it."""
        self.assertFalse(self.env.ref('qing_whatsapp.menu_compose', raise_if_not_found=False))
        self.assertFalse(self.env.ref('qing_whatsapp.action_compose', raise_if_not_found=False))
        with self.assertRaises(AccessError):
            self.env['qing.whatsapp.conversation'].with_user(self.operator).create(
                {'account_id': self.account.id, 'number': '34611000999'})


@tagged('post_install', '-at_install')
class TestContactChatSession(ContactChatCommon, HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_contact_chat()

    def _session_flag(self, login):
        self.authenticate(login, login)
        return self.make_jsonrpc_request('/web/session/get_session_info', {}).get('qing_whatsapp')

    def test_only_people_with_an_account_see_the_button(self):
        self.assertTrue(self._session_flag('contact_operator'))
        self.assertTrue(self._session_flag('contact_manager'))
        self.assertFalse(self._session_flag('contact_outsider'))
