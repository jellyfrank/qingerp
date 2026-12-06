import json
from datetime import timezone
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestWhatsappCartQuotation(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].set_bool('qing_whatsapp_sale.cart_quotations', True)
        cls.salesperson = new_test_user(
            cls.env, login='cart_salesperson', groups='qing_whatsapp.group_user,sales_team.group_sale_salesman',
        )
        cls.outsider = new_test_user(
            cls.env, login='outside_cart', groups='qing_whatsapp.group_user,sales_team.group_sale_salesman',
        )
        cls.account = cls.env['qing.whatsapp.account'].create({
            'name': 'Cart test account',
            'phone_uid': '621001',
            'waba_uid': '62101',
            'catalog_uid': '700001',
            'operator_ids': [Command.set(cls.salesperson.ids)],
            'cart_salesperson_id': cls.salesperson.id,
        })
        cls.partner = cls.env['res.partner'].create({'name': 'Cart customer', 'phone': '+32499123456'})
        cls.product = cls.env['product.product'].create({
            'name': 'Cart Test Display',
            'default_code': 'CART-SCREEN',
            'list_price': 62,
        })

    def _receive(self, message_id='incoming_cart', sku=None, quantity='2', currency=None, catalog_id=None, phone=None):
        item = {
            'product_retailer_id': sku or self.product.default_code,
            'quantity': quantity,
            'item_price': '0.01',
        }
        if currency:
            item['currency'] = currency
        return self.env['qing.whatsapp.event']._receive(self.account, 'message', {
            'id': message_id,
            'type': 'order',
            'from': phone or self.partner.phone.lstrip('+'),
            'timestamp': str(int(fields.Datetime.now().replace(tzinfo=timezone.utc).timestamp())),
            'order': {'catalog_id': catalog_id or self.account.catalog_uid, 'product_items': [item]},
        })

    def _cart(self, event):
        return self.env['qing.whatsapp.commerce.event'].search([('event_id', '=', event.id)])

    def test_cart_quotations_are_off_by_default(self):
        self.env['ir.config_parameter'].set_bool('qing_whatsapp_sale.cart_quotations', False)
        inbox = self._receive(message_id='cart_when_off')
        inbox._cron_process()
        cart = self._cart(inbox)
        self.assertEqual(cart.state, 'pending')
        self.assertFalse(cart.sale_order_id)
        with self.assertRaises(UserError):
            cart.with_user(self.salesperson).action_retry_cart_quotation()

    def test_checkout_creates_one_draft_with_erp_price(self):
        inbox = self._receive()
        inbox._cron_process()
        cart = self._cart(inbox)
        quote = cart.sale_order_id
        self.assertEqual(cart.state, 'handled')
        self.assertEqual(quote.state, 'draft')
        self.assertEqual(quote.company_id, self.account.company_id)
        self.assertEqual(quote.user_id, self.salesperson)
        self.assertEqual(quote.partner_id, self.partner)
        self.assertEqual(quote.qing_conversation_id, cart.conversation_id)
        self.assertEqual(quote.order_line.product_id, self.product)
        self.assertEqual(quote.order_line.product_uom_qty, 2)
        self.assertEqual(quote.order_line.price_unit, 62)
        self.assertFalse(self.env['qing.whatsapp.message'].search([
            ('conversation_id', '=', cart.conversation_id.id), ('direction', '=', 'out'),
        ]))
        self.assertEqual(self._receive(), inbox)
        inbox._cron_process()
        self.assertEqual(self._cart(inbox).sale_order_id, quote)
        with self.assertRaises(UserError):
            cart.with_user(self.salesperson).action_retry_cart_quotation()

    def test_unknown_sku_stays_pending_and_authorized_retry_uses_same_event(self):
        inbox = self._receive(sku='CART-UNKNOWN')
        inbox._cron_process()
        cart = self._cart(inbox)
        self.assertEqual(cart.state, 'pending')
        self.assertIn('CART-UNKNOWN', cart.quotation_issue)
        self.assertFalse(cart.sale_order_id)
        with self.assertRaises(AccessError):
            cart.with_user(self.outsider).action_retry_cart_quotation()

        self.product.default_code = 'CART-UNKNOWN'
        cart.with_user(self.salesperson).action_retry_cart_quotation()
        self.assertEqual(cart.state, 'handled')
        self.assertEqual(cart.sale_order_id.order_line.product_id, self.product)
        self.assertFalse(cart.quotation_issue)

    def test_invalid_payload_and_catalog_cannot_create_quotations(self):
        inboxes = (
            self._receive(message_id='bad_currency', currency='ZZZ', phone='32499123458'),
            self._receive(message_id='bad_catalog', catalog_id='123456'),
            self._receive(message_id='bad_quantity', quantity=True),
        )
        self.env['qing.whatsapp.event']._cron_process()
        for inbox in inboxes:
            cart = self._cart(inbox)
            self.assertEqual(cart.state, 'pending')
            self.assertTrue(cart.quotation_issue)
            self.assertFalse(cart.sale_order_id)
        self.assertFalse(self.env['res.partner'].search([('phone_sanitized', '=', '+32499123458')]))

    def test_new_customer_uses_account_company(self):
        inbox = self._receive(phone='32499123457')
        self.env['qing.whatsapp.event']._cron_process()
        cart = self._cart(inbox)
        self.assertEqual(cart.state, 'handled')
        self.assertEqual(cart.sale_order_id.partner_id.phone_sanitized, '+32499123457')
        self.assertEqual(cart.sale_order_id.partner_id.company_id, self.account.company_id)

    def test_disabled_account_keeps_cart_without_quote(self):
        self.account.cart_salesperson_id = False
        inbox = self._receive()
        inbox._cron_process()
        cart = self._cart(inbox)
        self.assertEqual(cart.state, 'pending')
        self.assertFalse(cart.sale_order_id)

    def test_sales_replies_through_original_account_with_quote_and_payment_link(self):
        self.env['qing.whatsapp.account'].create({
            'name': 'Second WhatsApp account',
            'phone_uid': '621002',
            'waba_uid': '62101',
            'operator_ids': [Command.set(self.salesperson.ids)],
        })
        inbox = self._receive()
        inbox._cron_process()
        cart = self._cart(inbox)
        order = cart.sale_order_id.with_user(self.salesperson)
        with patch.object(type(self.env['ir.actions.report']), '_render_qweb_pdf', return_value=(b'%PDF cart', 'pdf')):
            action = order.action_qing_whatsapp()
        Compose = self.env['qing.whatsapp.compose'].with_user(self.salesperson)
        quotation = Compose.browse(action['res_id'])
        self.assertEqual(quotation.account_id, self.account)
        self.assertEqual(quotation.conversation_id, cart.conversation_id)
        quotation.action_send()

        order.prepayment_percent = 1
        payment = Compose.browse(order.action_qing_whatsapp_payment_link()['res_id'])
        self.assertEqual(payment.kind, 'text')
        self.assertEqual(payment.conversation_id, cart.conversation_id)
        self.assertIn(order.get_portal_url(), payment.body)
        self.assertFalse(payment.attachment_id)
        payment.action_send()

        outbox = self.env['qing.whatsapp.message'].search([('sale_order_id', '=', order.id)], order='id')
        self.assertEqual(outbox.mapped('kind'), ['document', 'text'])
        self.assertEqual(outbox.mapped('state'), ['queued', 'queued'])
        self.assertEqual(order.state, 'draft')

    def test_payment_can_use_an_approved_template_after_window_closes(self):
        inbox = self._receive()
        inbox._cron_process()
        cart = self._cart(inbox)
        order = cart.sale_order_id.with_user(self.salesperson)
        order.prepayment_percent = 1
        cart.conversation_id.last_customer_at = False
        Compose = self.env['qing.whatsapp.compose'].with_user(self.salesperson)
        wizard = Compose.browse(order.action_qing_whatsapp_payment_link()['res_id'])
        with self.assertRaises(UserError), self.env.cr.savepoint():
            wizard.action_send()

        template = self.env['qing.whatsapp.template'].create({
            'name': 'quotation_payment',
            'account_id': self.account.id,
            'status': 'APPROVED',
            'components_json': json.dumps([{'type': 'BODY', 'text': 'Pay your quotation: {{1}}'}]),
            'sale_variable_ids': [Command.create({'source': 'portal_url', 'position': 1})],
        })
        wizard.write({'kind': 'template', 'template_id': template.id})
        wizard.action_send()
        message = self.env['qing.whatsapp.message'].search([('sale_order_id', '=', order.id)])
        self.assertEqual(message.template_id, template)
        self.assertIn(order.get_portal_url(), wizard.parameter_values)
        self.assertFalse(message.attachment_id)
