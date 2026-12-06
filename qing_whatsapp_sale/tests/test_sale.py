import json
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, ValidationError, UserError
from odoo.tests.common import TransactionCase, new_test_user


class TestWhatsappSale(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.operator = new_test_user(cls.env, login='wa_sales', groups='qing_whatsapp.group_user,sales_team.group_sale_salesman')
        cls.partner = cls.env['res.partner'].create({'name': 'Quotation customer', 'phone': '+32499000000'})
        cls.account = cls.env['qing.whatsapp.account'].create({'name': 'Sales WA', 'phone_uid': '321654',
            'waba_uid': '321654', 'operator_ids': [(6, 0, cls.operator.ids)]})
        cls.order = cls.env['sale.order'].with_user(cls.operator).create({'partner_id': cls.partner.id, 'user_id': cls.operator.id})
        cls.conversation = cls.env['qing.whatsapp.conversation']._find_or_create(cls.account, cls.partner.phone, cls.partner)
        cls.conversation.last_customer_at = fields.Datetime.now()

    def wizard(self):
        with patch.object(type(self.env['ir.actions.report']), '_render_qweb_pdf', return_value=(b'%PDF-1.4 test', 'pdf')):
            action = self.order.action_qing_whatsapp()
        return self.env['qing.whatsapp.compose'].with_user(self.operator).browse(action['res_id'])

    def test_quotation_smart_button(self):
        self.order.qing_conversation_id = self.conversation
        conversation = self.conversation.with_user(self.operator)
        self.assertEqual(conversation.sale_order_count, 1)
        action = conversation.action_view_quotations()
        self.assertEqual(self.env['sale.order'].with_user(self.operator).search(action['domain']), self.order)
        self.assertEqual(action['context']['default_qing_conversation_id'], self.conversation.id)
        self.assertEqual(action['context']['default_partner_id'], self.partner.id)

    def test_pdf_link_queue_and_business_association(self):
        wizard = self.wizard()
        self.assertIn('/my/orders/', wizard.body)
        wizard.action_send()
        message = self.env['qing.whatsapp.message'].search([('sale_order_id', '=', self.order.id)])
        self.assertEqual(message.kind, 'document')
        self.assertEqual(message.attachment_id.raw.content, b'%PDF-1.4 test')
        self.assertEqual(self.order.qing_conversation_id, self.conversation)
        self.assertTrue(message.discuss_message_id)
        self.assertEqual(message.sender_id, self.operator)

    def test_template_mapping_and_closed_window(self):
        wizard = self.wizard()
        self.conversation.last_customer_at = False
        template = self.env['qing.whatsapp.template'].create({'name': 'quotation_pdf', 'account_id': self.account.id,
            'status': 'APPROVED', 'components_json': json.dumps([{'type': 'HEADER', 'format': 'DOCUMENT'},
                {'type': 'BODY', 'text': 'Hello {{1}}, order {{2}}: {{3}}'}]),
            'sale_variable_ids': [(0, 0, {'source': source, 'position': i}) for i, source in enumerate(['customer', 'order', 'portal_url'], 1)]})
        wizard.write({'kind': 'template', 'template_id': template.id})
        wizard._fill_sale_variables()
        self.assertEqual(wizard.parameter_values.splitlines()[0], self.partner.name)
        wizard.action_send()
        message = self.env['qing.whatsapp.message'].search([('sale_order_id', '=', self.order.id)])
        self.assertEqual(message.template_id, template)
        self.assertEqual(message.media_kind, 'document')

    def test_changed_order_or_recipient_is_rejected(self):
        wizard = self.wizard()
        wizard.number = '+32499000001'
        with self.assertRaises(ValidationError):
            wizard.action_send()
        wizard.number = self.partner.phone
        self.order.note = 'Changed after preview'
        self.order.flush_recordset()
        self.env.cr.execute("UPDATE sale_order SET write_date=write_date + interval '1 second' WHERE id=%s", [self.order.id])
        self.order.invalidate_recordset()
        with self.assertRaises(ValidationError):
            wizard.action_send()

    def test_send_time_permissions_and_cancelled_order(self):
        wizard = self.wizard()
        wizard.action_send()
        message = self.env['qing.whatsapp.message'].search([('sale_order_id', '=', self.order.id)])
        self.order.state = 'cancel'
        with self.assertRaises(UserError):
            message._preflight()

    def test_only_customers_linked_to_whatsapp_get_the_buttons(self):
        order = self.order.with_user(self.operator)
        self.assertTrue(order.qing_whatsapp_bound)
        stranger = self.env['res.partner'].create({'name': 'No WhatsApp', 'phone': '+32499000099'})
        other = self.env['sale.order'].with_user(self.operator).create({'partner_id': stranger.id})
        self.assertFalse(other.qing_whatsapp_bound)
        with self.assertRaises(UserError):
            other.action_qing_whatsapp()
        # A conversation of the parent company does not link its people.
        person = self.env['res.partner'].create({'name': 'Buyer', 'parent_id': self.partner.id, 'phone': self.partner.phone})
        self.assertFalse(self.env['sale.order'].with_user(self.operator).create({'partner_id': person.id}).qing_whatsapp_bound)
        # Only people who send from the conversation's active account see the buttons.
        outsider = new_test_user(self.env, login='wa_other', groups='qing_whatsapp.group_user,sales_team.group_sale_salesman_all_leads')
        self.assertFalse(self.order.with_user(outsider).qing_whatsapp_bound)
        self.account.active = False
        order.invalidate_recordset(['qing_whatsapp_bound'])
        self.assertFalse(order.qing_whatsapp_bound)

    def test_quotation_goes_to_the_linked_conversation_not_the_phone_field(self):
        self.partner.phone = '+32499000077'
        wizard = self.wizard()
        self.assertEqual(wizard.conversation_id, self.conversation)
        self.assertEqual(wizard.number, self.conversation.number)
        wizard.action_send()
        message = self.env['qing.whatsapp.message'].search([('sale_order_id', '=', self.order.id)])
        self.assertEqual(message.conversation_id, self.conversation)
        self.assertEqual(self.order.qing_conversation_id, self.conversation)

    def test_customer_with_hidden_number_can_receive_quotation(self):
        hidden = self.env['qing.whatsapp.conversation']._find_or_create(self.account, user_uid='US.1234567890', partner=self.env['res.partner'].create({'name': 'Hidden number'}))
        hidden.last_customer_at = fields.Datetime.now()
        order = self.env['sale.order'].with_user(self.operator).create({'partner_id': hidden.partner_id.id})
        self.assertTrue(order.qing_whatsapp_bound)
        with patch.object(type(self.env['ir.actions.report']), '_render_qweb_pdf', return_value=(b'%PDF-1.4 test', 'pdf')):
            wizard = self.env['qing.whatsapp.compose'].with_user(self.operator).browse(order.action_qing_whatsapp()['res_id'])
        self.assertEqual(wizard.conversation_id, hidden)
        self.assertFalse(wizard.number)
        wizard.action_send()
        self.assertEqual(order.qing_conversation_id, hidden)

    def test_another_conversation_of_the_customer_is_refused_once_linked(self):
        second = self.env['qing.whatsapp.account'].create({'name': 'Second WA', 'phone_uid': '321655',
            'waba_uid': '321655', 'operator_ids': [(6, 0, self.operator.ids)]})
        other = self.env['qing.whatsapp.conversation']._find_or_create(second, self.partner.phone, self.partner)
        self.order.qing_conversation_id = self.conversation
        wizard = self.wizard()
        self.assertEqual(wizard.conversation_id, self.conversation)
        with self.assertRaises(ValidationError):
            self.order.with_user(self.operator)._qing_check_send(other.with_user(self.operator))

    def test_quotation_button_is_a_whatsapp_icon_beside_email(self):
        arch = self.env['sale.order'].with_user(self.operator).get_views([(False, 'form')])['views']['form']['arch']
        header = arch[arch.index('<header'):arch.index('</header>')]
        self.assertIn('icon="oi_whatsapp"', header)
        self.assertLess(header.index('id="quotation_send"'), header.index('name="action_qing_whatsapp"'))
        self.assertLess(header.index('name="action_qing_whatsapp"'), header.index('name="action_preview_sale_order"'))

    def test_create_quotation_needs_contact(self):
        self.conversation.partner_id = False
        with self.assertRaises(UserError):
            self.conversation.with_user(self.operator).action_new_quotation()
