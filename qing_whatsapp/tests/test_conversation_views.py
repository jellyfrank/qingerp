from datetime import timedelta
from lxml import etree

from odoo import fields
from odoo.tests.common import TransactionCase
from odoo.tools.safe_eval import safe_eval

from .test_contact_chat import ContactChatCommon


class TestConversationViews(ContactChatCommon, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_contact_chat()
        cls.Conversation = cls.env['qing.whatsapp.conversation']
        cls.conversation = cls.Conversation._find_or_create(cls.account, '34611000321', cls.customer)
        cls.conversation.last_customer_at = fields.Datetime.now() - timedelta(minutes=5)

    def _contacts(self, user):
        action = self.env['ir.actions.act_window']._for_xml_id('qing_whatsapp.action_contacts')
        return self.env['res.partner'].with_user(user).search(safe_eval(action['domain']))

    def test_message_smart_button(self):
        Message = self.env['qing.whatsapp.message'].with_user(self.operator)
        for key in ('views-1', 'views-2'):
            Message._enqueue(self.conversation, 'text', {'body': 'Hello'}, request_key=key)
        conversation = self.conversation.with_user(self.operator)
        self.assertEqual(conversation.whatsapp_message_count, 2)
        action = conversation.action_view_messages()
        self.assertEqual(action['res_model'], 'qing.whatsapp.message')
        self.assertEqual(Message.search(action['domain']), self.conversation.whatsapp_message_ids)

    def test_cards_tell_whether_the_customer_can_be_answered(self):
        self.assertTrue(self.conversation.window_open)
        self.conversation.last_customer_at = fields.Datetime.now() - timedelta(hours=30)
        self.assertFalse(self.conversation.window_open)
        self.conversation.last_customer_at = False
        self.assertFalse(self.conversation.window_open)

    def test_contacts_menu_lists_people_with_a_conversation_the_user_can_see(self):
        Partner = self.env['res.partner']
        quiet = Partner.create({'name': 'Never wrote', 'phone': '+34 611 000 322'})
        elsewhere = Partner.create({'name': 'Other number customer'})
        other_account = self.env['qing.whatsapp.account'].create({
            'name': 'Other account', 'phone_uid': '7654322', 'waba_uid': '7654322'})
        self.Conversation._find_or_create(other_account, '34611000323', elsewhere)
        operator_sees = self._contacts(self.operator)
        self.assertIn(self.customer, operator_sees)
        self.assertNotIn(quiet, operator_sees)
        self.assertNotIn(elsewhere, operator_sees, 'Only conversations of the accounts the operator answers')
        self.assertIn(elsewhere, self._contacts(self.manager))

    def test_views(self):
        views = self.Conversation.with_user(self.operator).get_views(
            [(False, 'kanban'), (False, 'list'), (False, 'form'), (False, 'search')])['views']
        kanban = etree.fromstring(views['kanban']['arch'])
        self.assertTrue(kanban.xpath("//field[@name='partner_id'][@widget='image']"), 'Cards show the contact picture')
        self.assertTrue(kanban.xpath("//field[@name='state']"))
        form = etree.fromstring(views['form']['arch'])
        self.assertFalse(form.xpath('//notebook'), 'Messages moved to a smart button')
        self.assertTrue(form.xpath("//div[@name='button_box']/button[@name='action_view_messages']"))
        action = self.env['ir.actions.act_window']._for_xml_id('qing_whatsapp.action_conversations')
        self.assertTrue(action['view_mode'].startswith('kanban'))
        compose = etree.fromstring(self.env['qing.whatsapp.compose'].with_user(self.operator).get_views(
            [(False, 'form')])['views']['form']['arch'])
        self.assertTrue(compose.xpath("//div[hasclass('alert')][@invisible='not needs_template']"),
                        'The composer explains the 24-hour window')
        menus = self.env.ref('qing_whatsapp.menu_root').with_user(self.operator).child_id
        self.assertEqual(menus[:1], self.env.ref('qing_whatsapp.menu_contacts'), 'Contacts come first in the sidebar')
