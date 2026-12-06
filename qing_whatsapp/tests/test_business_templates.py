import json
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests.common import TransactionCase, new_test_user

from ..services.business_templates import INVOICE_ISSUED, ORDER_CONFIRMED, ORDER_SHIPPED
from ..services.cloud_api import CloudAPI, CloudError


class TestWhatsappBusinessTemplates(TransactionCase):

    def test_load_and_submit_business_templates(self):
        manager = new_test_user(self.env, login='business_template_manager',
                                groups='qing_whatsapp.group_manager')
        operator = new_test_user(self.env, login='business_template_operator',
                                 groups='qing_whatsapp.group_user')
        account = self.env['qing.whatsapp.account'].create({
            'name': 'Business template sender', 'phone_uid': '810109', 'waba_uid': '810110',
            'app_uid': '810111', 'access_token': 'test-token', 'operator_ids': [(4, operator.id)],
        })
        with self.assertRaises(AccessError):
            account.with_user(operator).action_prepare_business_templates()
        account = account.with_user(manager).with_context(lang='en_US')
        action = account.action_prepare_business_templates()
        Template = self.env['qing.whatsapp.template'].with_user(manager)
        templates = Template.search(action['domain'])
        self.assertEqual(set(templates.mapped('name')), {INVOICE_ISSUED, ORDER_CONFIRMED, ORDER_SHIPPED})
        self.assertEqual(set(templates.mapped('status')), {'DRAFT'})
        self.assertEqual(len(Template.search(account.action_prepare_business_templates()['domain'])), 3)

        with self.assertRaises(AccessError):
            templates.with_user(operator).action_submit_batch()

        def submit(_client, method, endpoint, **kwargs):
            self.assertEqual((method, endpoint), ('POST', '810110/message_templates'))
            payload = kwargs['payload']
            if payload['name'] == ORDER_SHIPPED:
                raise CloudError('network', uncertain=True)
            components = payload['components']
            self.assertEqual(components[-1]['example']['body_text'][0][0], 'Example Purchasing Ltd.')
            if payload['name'] == INVOICE_ISSUED:
                self.assertEqual(components[0]['example'], {'header_handle': ['sample-handle']})
            return {'id': 'meta-' + payload['name'], 'status': 'PENDING'}

        with patch.object(CloudAPI, 'upload_template_sample', return_value='sample-handle') as upload, \
                patch.object(CloudAPI, 'request', autospec=True, side_effect=submit) as request:
            result = templates.action_submit_batch()
            self.assertEqual(result['params']['type'], 'warning')
            self.assertEqual(request.call_count, 3)
            self.assertEqual(upload.call_count, 1)
            self.assertTrue(upload.call_args.args[-1].startswith(b'%PDF-'))
            self.assertEqual(upload.call_args.args[:2], ('810111', 'invoice-example.pdf'))
            templates.action_submit_batch()
            self.assertEqual(request.call_count, 3)
        self.assertEqual(templates.filtered(lambda t: t.name == ORDER_SHIPPED).status, 'UNKNOWN')
        invoice = templates.filtered(lambda t: t.name == INVOICE_ISSUED)
        self.assertEqual(invoice.status, 'PENDING')
        self.assertNotIn('example', json.loads(invoice.components_json)[0])
        self.assertEqual(templates.filtered(lambda t: t.name == ORDER_CONFIRMED).status, 'PENDING')
