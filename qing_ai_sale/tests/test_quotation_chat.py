import json
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestQuotationChat(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.salesperson = new_test_user(
            cls.env, login='quotation-chat-salesperson', groups='sales_team.group_sale_salesman',
        )
        cls.colleague = new_test_user(
            cls.env, login='quotation-chat-colleague', groups='sales_team.group_sale_salesman_all_leads',
        )
        cls.customer = cls.env['res.partner'].create({'name': 'Quotation Context Customer'})
        cls.product = cls.env['product.product'].create({'name': 'Quotation Context Product'})
        cls.quotation_a = cls._make_quotation('Only in quotation A')
        cls.quotation_b = cls._make_quotation('Only in quotation B')

    @classmethod
    def _make_quotation(cls, description):
        return cls.env['sale.order'].create({
            'name': description.rsplit(' ', 1)[-1] + '-QUOTE-TEST',
            'partner_id': cls.customer.id,
            'user_id': cls.salesperson.id,
            'order_line': [Command.create({
                'name': description,
                'product_id': cls.product.id,
                'product_uom_qty': 3,
                'price_unit': 42,
            })],
        })

    def _open(self, quotation, user=None):
        Conversation = self.env['qing.ai.conversation'].with_user(user or self.salesperson)
        return Conversation.browse(Conversation.assistant_open_for_quotation(quotation.id))

    def test_reopen_retains_history_and_reads_current_header_and_lines(self):
        conversation = self._open(self.quotation_a)
        other_quote = self._open(self.quotation_b)
        self.assertNotEqual(conversation, other_quote)
        self.assertEqual(conversation, self._open(self.quotation_a))
        self.assertEqual(conversation.name, self.quotation_a.name)
        reply = {'text': 'Fixture reply', 'model': 'fixture', 'usage': {}}
        with patch.object(type(self.env['qing.ai.service']), '_complete_text', return_value=reply) as complete:
            conversation.assistant_send('Summarize quotation A', task='summarize')
            first = json.loads(json.loads(complete.call_args.args[0])['record_context'])
            self.assertIn(self.customer.name, first['fields']['partner_id'])
            self.assertEqual(first['fields']['name'], 'A-QUOTE-TEST')
            self.assertEqual(first['fields']['order_line'][0]['name'], 'Only in quotation A')
            self.assertEqual(first['fields']['order_line'][0]['product_uom_qty'], 3)
            self.assertEqual(first['fields']['amount_untaxed'], 126.0)
            self.assertEqual(first['fields']['order_line'][0]['price_subtotal'], 126.0)
            self.quotation_a.order_line.write({'name': 'Latest saved line A', 'product_uom_qty': 7})
            conversation.assistant_send('Summarize the latest changes', task='summarize')
            updated = json.loads(json.loads(complete.call_args.args[0])['record_context'])
            self.assertEqual(updated['fields']['order_line'][0]['name'], 'Latest saved line A')
            self.assertEqual(updated['fields']['order_line'][0]['product_uom_qty'], 7)
            self.assertNotIn('Only in quotation B', str(updated))

        reopened = self._open(self.quotation_a).assistant_open()
        self.assertEqual([row['role'] for row in reopened['messages']], ['user', 'assistant', 'user', 'assistant'])
        self.assertEqual(other_quote.assistant_open()['messages'], [])

    def test_quotation_access_and_conversation_owner_are_checked(self):
        conversation = self._open(self.quotation_a)
        self.assertNotEqual(conversation.id, self._open(self.quotation_a, self.colleague).id)
        with self.assertRaises(AccessError):
            conversation.with_user(self.colleague).assistant_open()
        another_company = self.env['res.company'].create({'name': 'Quotation Context Other Company'})
        self.salesperson.company_ids = [Command.link(another_company.id)]
        with self.assertRaises(AccessError):
            conversation.with_company(another_company).assistant_open_for_quotation(self.quotation_a.id)
        self.quotation_b.user_id = self.colleague
        with self.assertRaises(AccessError):
            self._open(self.quotation_b)
        self.env['ir.config_parameter'].sudo().set_bool('qing_ai.assistant_data_access', False)
        self.assertFalse(self._open(self.quotation_a))
        self.assertTrue(conversation.assistant_open()['context_unavailable'])
        with patch.object(type(self.env['qing.ai.service']), '_complete_text') as complete:
            with self.assertRaises(AccessError):
                conversation.assistant_send('Summarize', task='summarize')
            complete.assert_not_called()

    def test_quotation_reads_all_lines_in_order(self):
        for count in (50, 150):
            with self.subTest(count=count):
                self.quotation_a.order_line.unlink()
                self.quotation_a.order_line = [
                    Command.create({
                        'display_type': 'line_note',
                        'name': f'Quotation note {sequence}',
                        'sequence': sequence,
                    })
                    for sequence in range(count, 0, -1)
                ]
                lines = self._open(self.quotation_a)._context_payload()['fields']['order_line']
                self.assertEqual(len(lines), count)
                self.assertEqual(lines[0]['name'], 'Quotation note 1')
                self.assertEqual(lines[-1]['name'], f'Quotation note {count}')
