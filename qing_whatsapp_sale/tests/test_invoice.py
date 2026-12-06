from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.qing_whatsapp.services.business_templates import INVOICE_ISSUED
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import new_test_user


class TestWhatsappInvoice(AccountTestInvoicingCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.operator = new_test_user(cls.env, login='invoice_wa_operator',
                                     groups='qing_whatsapp.group_user,account.group_account_invoice')
        cls.customer_company = cls.env['res.partner'].create({'name': 'Invoice Company', 'is_company': True})
        cls.contact = cls.env['res.partner'].create({'name': 'Billing Contact', 'parent_id': cls.customer_company.id})
        cls.manager = new_test_user(cls.env, login='invoice_template_manager', groups='qing_whatsapp.group_manager')
        cls.account = cls.env['qing.whatsapp.account'].with_user(cls.manager).create({
            'name': 'Invoice sender', 'phone_uid': '710109', 'waba_uid': '710110',
            'operator_ids': [(4, cls.operator.id)],
        })
        Conversation = cls.env['qing.whatsapp.conversation'].sudo()
        cls.conversation = Conversation._find_or_create(cls.account.sudo(), '+34611000771', cls.contact)
        cls.conversation.last_customer_at = fields.Datetime.now()
        cls.invoice = cls.init_invoice('out_invoice', partner=cls.contact, products=cls.product_a,
                                       invoice_date=fields.Date.today(), post=True)

    def _open_composer(self):
        with patch.object(type(self.env['ir.actions.report']), '_render_qweb_pdf',
                          return_value=(b'%PDF-1.4 invoice', 'pdf')) as report:
            action = self.invoice.with_user(self.operator).action_qing_whatsapp_invoice()
        report.assert_called_once()
        self.assertEqual(report.call_args.kwargs['res_ids'], self.invoice.ids)
        return self.env['qing.whatsapp.compose'].with_user(self.operator).with_context(
            **action['context'],
        ).browse(action['res_id'])

    def test_posted_invoice_queues_pdf_for_the_linked_contact(self):
        wizard = self._open_composer()
        self.assertEqual(wizard.conversation_id, self.conversation)
        self.assertEqual(wizard.attachment_id.raw.content, b'%PDF-1.4 invoice')
        self.assertEqual(wizard.action_preview_invoice_pdf()['target'], 'new')
        self.assertEqual(wizard.action_send()['type'], 'ir.actions.act_window_close')
        self.assertEqual(wizard.action_send()['type'], 'ir.actions.act_window_close')
        msg = self.env['qing.whatsapp.message'].sudo().search([('invoice_id', '=', self.invoice.id)])
        self.assertEqual(len(msg), 1)
        self.assertEqual(msg.conversation_id, self.conversation)
        self.assertEqual(msg.kind, 'document')
        self.assertFalse(msg.attachment_id.public)
        self.assertEqual(msg.attachment_id.raw.content, b'%PDF-1.4 invoice')

    def test_template_fills_customer_company_and_invoice_number(self):
        self.conversation.last_customer_at = fields.Datetime.now() - timedelta(days=2)
        action = self.account.with_context(lang='en_US').action_prepare_business_templates()
        template = self.env['qing.whatsapp.template'].sudo().search(action['domain']).filtered(
            lambda record: record.name == INVOICE_ISSUED,
        )
        template.status = 'APPROVED'
        wizard = self._open_composer()
        self.assertEqual(wizard.kind, 'template')
        self.assertEqual(wizard.template_id, template)
        wizard.action_send()
        message = self.env['qing.whatsapp.message'].sudo().search([('invoice_id', '=', self.invoice.id)])
        self.assertEqual(message.media_kind, 'document')
        self.assertEqual([value['text'] for value in message.payload['template']['components'][0]['parameters']],
                         [self.customer_company.name, self.invoice.name])

    def test_invoice_preview_rejects_unlinked_recipient_and_changes(self):
        wizard = self._open_composer()
        other = self.env['qing.whatsapp.conversation'].sudo()._find_or_create(self.account.sudo(), '+34611000772', self.partner_a)
        wizard.conversation_id = other
        with self.assertRaises(AccessError):
            wizard.action_send()
        wizard.conversation_id = self.conversation
        with self.assertRaises(ValidationError):
            wizard.attachment_id = False
        wizard.sudo().invoice_snapshot_at = fields.Datetime.now() - timedelta(days=1)
        with self.assertRaises(ValidationError):
            wizard.action_send()
        self.invoice.button_draft()
        with self.assertRaises(UserError):
            self.invoice.with_user(self.operator).action_qing_whatsapp_invoice()
