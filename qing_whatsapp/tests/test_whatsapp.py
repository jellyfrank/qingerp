import hashlib
import hmac
import json
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import TransactionCase, new_test_user
from ..services.cloud_api import CloudAPI, CloudError, valid_signature
from ..models.whatsapp_message import SEND_SOON_LIMIT, _send_after_commit
from ..services.commerce import product_message, product_list, flow_message, reply_buttons, shop_link


class TestWhatsapp(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.operator = new_test_user(cls.env, login='wa_operator', groups='qing_whatsapp.group_user')
        cls.manager = new_test_user(cls.env, login='wa_manager', groups='qing_whatsapp.group_manager')
        cls.visitor = new_test_user(cls.env, login='wa_visitor', groups='base.group_user')
        cls.account = cls.env['qing.whatsapp.account'].create({'name': 'Test WA', 'phone_uid': '12345',
            'waba_uid': '67890', 'access_token': 'test-token', 'app_secret': 'test-secret',
            'operator_ids': [(6, 0, cls.operator.ids)]})
        cls.conversation = cls.env['qing.whatsapp.conversation']._find_or_create(cls.account, '+32499000000')
        cls.conversation.last_customer_at = fields.Datetime.now()
        cls.template = cls.env['qing.whatsapp.template'].create({'name': 'test_order', 'account_id': cls.account.id,
            'language': 'en_US', 'status': 'APPROVED', 'remote_uid': '100'})
        cls.Message = cls.env['qing.whatsapp.message']
        cls.Event = cls.env['qing.whatsapp.event']

    def enqueue(self, key='request1', **kwargs):
        return self.Message.with_user(self.operator)._enqueue(self.conversation, 'text', {'body': 'hello'}, request_key=key, **kwargs)

    def event(self, uid='in1', kind='text', content=None):
        value = {'id': uid, 'from': '32499000000', 'timestamp': str(int(fields.Datetime.now().timestamp())), 'type': kind,
                 kind: content or {'body': 'hello'}}
        return self.Event._receive(self.account, 'message', value)

    def test_enqueue_is_async_and_idempotent(self):
        with patch.object(CloudAPI, 'send') as send:
            message = self.enqueue()
            self.assertEqual(message.state, 'queued')
            self.assertEqual(self.enqueue(), message)
            send.assert_not_called()
        with self.assertRaises(ValidationError):
            self.Message.with_user(self.operator)._enqueue(self.conversation, 'text', {'body': 'different'}, request_key='request1')

    def test_replies_are_sent_right_after_commit(self):
        with patch('odoo.addons.qing_whatsapp.services.immediate.enabled', return_value=True):
            message = self.enqueue()
        self.assertEqual(self.env.cr.postcommit.data['qing_whatsapp.send_soon'], message.ids)
        with patch.object(type(self.Message), '_send_queued') as send:
            _send_after_commit(self.env.registry, self.Message._name, message.ids)
            send.assert_called_once_with(message.ids)
            send.reset_mock()
            _send_after_commit(self.env.registry, self.Message._name, list(range(1, SEND_SOON_LIMIT + 2)))
            send.assert_not_called()

    def test_new_customer_messages_do_not_wait_for_the_scheduled_action(self):
        message = self.event('now1')
        status = self.Event._receive(self.account, 'status', {'id': 'wamid.unknown', 'status': 'delivered',
                                                               'timestamp': str(int(fields.Datetime.now().timestamp()))})
        self.Event._process_new_messages((message | status).ids)
        self.assertEqual(message.state, 'done')
        self.assertEqual(status.state, 'pending', 'Delivery statuses stay with the scheduled action')
        self.assertTrue(self.Message.search([('provider_uid', '=', 'now1'), ('direction', '=', 'in')]))

    def test_no_window_no_free_text(self):
        self.conversation.last_customer_at = fields.Datetime.now() - timedelta(hours=25)
        with self.assertRaises(UserError):
            self.enqueue()
        message = self.Message.with_user(self.operator)._enqueue(self.conversation, 'template', [],
            request_key='template', template=self.template)
        self.assertEqual(message.state, 'queued')

    def test_preflight_rechecks_user(self):
        message = self.enqueue()
        self.operator.active = False
        with self.assertRaises(AccessError):
            message._preflight()

    def test_preflight_rechecks_window_and_template(self):
        message = self.enqueue()
        self.conversation.last_customer_at = fields.Datetime.now() - timedelta(hours=25)
        with self.assertRaises(UserError):
            message._preflight()
        template_msg = self.Message.with_user(self.operator)._enqueue(self.conversation, 'template', [], request_key='tpl', template=self.template)
        self.template.status = 'PAUSED'
        with self.assertRaises(UserError):
            template_msg._preflight()

    def test_status_never_regresses(self):
        message = self.enqueue()
        message._apply_status('read', 'wamid.1')
        message._apply_status('delivered')
        message._apply_status('sent')
        message._apply_status('failed')
        message._record_transport_error({'state': 'unknown'})
        self.assertEqual(message.state, 'read')

    def test_early_receipt_waits_then_matches(self):
        event = self.Event._receive(self.account, 'status', {'id': 'wamid.early', 'status': 'read'})
        event._process()
        self.assertEqual(event.state, 'waiting')
        message = self.enqueue()
        message.provider_uid = 'wamid.early'
        event._process()
        self.assertEqual(event.state, 'done')
        self.assertEqual(message.state, 'read')

    def test_callback_data_matches_unknown(self):
        message = self.enqueue()
        message.state = 'unknown'
        event = self.Event._receive(self.account, 'status', {'id': 'wamid.recovered', 'status': 'delivered',
                                                         'biz_opaque_callback_data': 'request1'})
        event._process()
        self.assertEqual(message.provider_uid, 'wamid.recovered')
        self.assertEqual(message.state, 'delivered')

    def test_duplicate_inbound(self):
        event = self.event()
        self.assertEqual(self.event(), event)
        self.Event._cron_process()
        self.Event._cron_process()
        self.assertEqual(event.state, 'done')
        self.assertEqual(self.Message.search_count([('provider_uid', '=', 'in1')]), 1)

    def test_optout_persists_after_question(self):
        self.event(content={'body': 'STOP promotions!'})._process()
        consent = self.env['qing.whatsapp.consent'].search([('conversation_id', '=', self.conversation.id)], limit=1)
        self.assertEqual(consent.state, 'revoked')
        self.event(uid='question', content={'body': 'Where is my order?'})._process()
        self.assertEqual(consent.state, 'revoked')
        self.template.category = 'MARKETING'
        with self.assertRaises(UserError):
            self.Message.with_user(self.operator)._enqueue(self.conversation, 'template', [], request_key='marketing', template=self.template)
        self.enqueue('service_question')

    def test_marketing_needs_evidence(self):
        self.template.category = 'MARKETING'
        with self.assertRaises(UserError):
            self.Message.with_user(self.operator)._enqueue(self.conversation, 'template', [], request_key='marketing', template=self.template)
        self.env['qing.whatsapp.consent'].create({'conversation_id': self.conversation.id,
            'purpose': 'marketing', 'state': 'granted', 'evidence': 'Customer consent form'})
        message = self.Message.with_user(self.operator)._enqueue(self.conversation, 'template', [], request_key='marketing', template=self.template)
        self.assertEqual(message.purpose, 'marketing')

    def _first_contact_wizard(self, user=None):
        return self.env['qing.whatsapp.compose'].with_user(user or self.manager).create({
            'account_id': self.account.id,
            'number': '+32499123456',
            'kind': 'template',
            'template_id': self.template.id,
        })

    def _open_authorization(self, compose):
        action = compose.action_open_authorization()
        return self.env[action['res_model']].with_user(compose.env.user).browse(action['res_id'])

    def test_record_service_authorization_before_first_template(self):
        compose = self._first_contact_wizard()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            compose.action_send()

        authorization = self._open_authorization(compose)
        self.assertEqual(authorization.number, '+32499123456')
        self.assertEqual(authorization.purpose, 'service')
        authorization.evidence = '  Customer accepted the contact form on 2026-12-05, record A12  '
        result = authorization.action_record_authorization()
        self.assertEqual(result['params']['next']['res_id'], compose.id)
        authorization.action_record_authorization()

        recipient = self.env['qing.whatsapp.conversation']._find_identity(self.account, '32499123456', False)
        self.assertFalse(recipient.last_customer_at)
        self.assertFalse(recipient.whatsapp_message_ids)
        Consent = self.env['qing.whatsapp.consent']
        evidence_domain = [('conversation_id', '=', recipient.id), ('purpose', '=', 'service')]
        consent = Consent.search(evidence_domain)
        self.assertEqual(consent.state, 'granted')
        self.assertEqual(consent.evidence, 'Customer accepted the contact form on 2026-12-05, record A12')
        self.assertEqual(consent.create_uid, self.manager)
        self.assertEqual(len(consent), 1)
        duplicate = self._open_authorization(compose)
        duplicate.evidence = consent.evidence
        duplicate.action_record_authorization()
        self.assertEqual(Consent.search(evidence_domain), consent)
        compose.action_send()
        self.assertEqual(recipient.whatsapp_message_ids.state, 'queued')
        self.assertEqual(recipient.whatsapp_message_ids.template_id, self.template)

    def test_authorization_stays_with_recipient_and_requires_evidence(self):
        compose = self._first_contact_wizard()
        authorization = self._open_authorization(compose)
        authorization.evidence = '   '
        with self.assertRaises(ValidationError):
            authorization.action_record_authorization()
        authorization.evidence = 'Customer acceptance A12'
        compose.number = '+32499123457'
        with self.assertRaises(ValidationError):
            authorization.action_record_authorization()
        self.assertFalse(self.env['qing.whatsapp.conversation']._find_identity(self.account, '32499123456', False))
        self.assertFalse(self.env['qing.whatsapp.conversation']._find_identity(self.account, '32499123457', False))
        self.assertEqual(authorization.action_back_to_message()['res_id'], compose.id)

    def test_first_contact_authorization_respects_role_purpose_and_approval(self):
        compose = self._first_contact_wizard(self.operator)
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            compose.action_open_authorization()

        compose = self._first_contact_wizard()
        self.template.category = 'MARKETING'
        authorization = self._open_authorization(compose)
        self.assertEqual(authorization.purpose, 'marketing')
        authorization.write({'purpose': 'service', 'evidence': 'Customer accepted service notifications'})
        authorization.action_record_authorization()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            compose.action_send()

        authorization = self._open_authorization(compose)
        authorization.evidence = 'Customer separately accepted marketing messages'
        authorization.action_record_authorization()
        self.template.status = 'PENDING'
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            compose.action_send()
        self.template.status = 'APPROVED'
        compose.action_send()
        recipient = self.env['qing.whatsapp.conversation']._find_identity(self.account, '32499123456', False)
        self.assertEqual(recipient.whatsapp_message_ids.purpose, 'marketing')

    def test_permission_boundaries(self):
        message = self.enqueue()
        with self.assertRaises(AccessError):
            message.with_user(self.operator).write({'state': 'read'})
        with self.assertRaises(AccessError):
            self.account.with_user(self.operator).read(['access_token'])
        with self.assertRaises(AccessError):
            self.Message.with_user(self.visitor)._enqueue(self.conversation, 'text', {'body': 'bad'}, request_key='bad')
        with self.assertRaises(AccessError):
            self.conversation.with_user(self.operator).write({'last_customer_at': fields.Datetime.now()})
        with self.assertRaises(AccessError):
            self.template.with_user(self.manager).write({'status': 'APPROVED'})

    def test_other_company_and_unassigned_user(self):
        other_company = self.env['res.company'].create({'name': 'Other'})
        other = self.env['qing.whatsapp.account'].create({'name': 'Other WA', 'phone_uid': '54321', 'waba_uid': '111', 'company_id': other_company.id})
        with self.assertRaises(AccessError):
            other.with_user(self.manager).read(['name'])
        stranger = new_test_user(self.env, login='stranger_wa', groups='qing_whatsapp.group_user')
        with self.assertRaises(AccessError):
            self.account.with_user(stranger)._assert_operator()

    def test_immutable_account_identity(self):
        with self.assertRaises(ValidationError):
            self.account.write({'phone_uid': '999'})

    def test_cancel_only_before_send(self):
        message = self.enqueue()
        message.with_user(self.operator).action_cancel()
        self.assertEqual(message.state, 'cancelled')
        message.state = 'unknown'
        with self.assertRaises(UserError):
            message.with_user(self.operator).action_cancel()

    def test_template_edit_resets_approval(self):
        self.template.with_user(self.manager).write({'components_json': '[{"type":"BODY","text":"New text"}]'})
        self.assertEqual(self.template.status, 'DRAFT')

    def test_media_snapshot_and_integrity(self):
        attachment = self.env['ir.attachment'].create({'name': 'test.txt', 'raw': b'original', 'mimetype': 'text/plain',
            'res_model': self.conversation._name, 'res_id': self.conversation.id})
        message = self.Message.with_user(self.operator)._enqueue(self.conversation, 'document', {}, request_key='media', attachment=attachment)
        attachment.raw = b'changed'
        self.assertEqual(message.attachment_id.raw.content, b'original')
        message.attachment_id.raw = b'tampered'
        with self.assertRaises(CloudError):
            message._send_cloud()

    def test_bad_event_does_not_block_good(self):
        bad = self.Event._receive(self.account, 'message', {'id': 'bad'})
        good = self.event()
        self.Event._cron_process()
        self.assertEqual(bad.state, 'retry')
        self.assertEqual(good.state, 'done')

    def test_unknown_message_preserved(self):
        event = self.event(kind='future_type', content={'example': True})
        event._process()
        message = self.Message.search([('provider_uid', '=', 'in1')])
        self.assertEqual(message.kind, 'other')
        self.assertTrue(message.payload)

    def test_order_extension_is_pending_not_order_creation(self):
        orders_before = self.env['sale.order'].search_count([]) if 'sale.order' in self.env.registry else 0
        event = self.event(kind='order', content={'catalog_id': 'cat', 'product_items': [{'product_retailer_id': 'SKU1', 'quantity': 2}]})
        event._process()
        commerce = self.env['qing.whatsapp.commerce.event'].search([('event_id', '=', event.id)])
        self.assertEqual(commerce.state, 'pending')
        self.assertEqual(commerce.payload['catalog_id'], 'cat')
        if 'sale.order' in self.env.registry:
            self.assertEqual(self.env['sale.order'].search_count([]), orders_before)

    def test_commerce_builders_and_same_outbox(self):
        payload = product_message('cat', 'SKU1')
        message = self.conversation.with_user(self.operator)._queue_commerce_message(payload, 'product')
        self.assertEqual(message.payload['interactive']['action']['product_retailer_id'], 'SKU1')
        self.assertEqual(message.state, 'queued')
        with self.assertRaises(ValueError):
            shop_link('http://shop.example', 'Shop', 'Open')
        with self.assertRaises(ValueError):
            product_list('cat', 'Title', 'Body', [])
        self.assertEqual(flow_message('flow1', 'token', 'Start', 'WELCOME', 'Welcome')['type'], 'flow')

    def test_signature(self):
        raw = b'{"entry":[]}'
        signature = 'sha256=' + hmac.new(b'secret', raw, hashlib.sha256).hexdigest()
        self.assertTrue(valid_signature(raw, signature, 'secret'))
        self.assertFalse(valid_signature(raw + b' ', signature, 'secret'))
        self.assertFalse(valid_signature(raw, None, 'secret'))

    def test_transport_uncertainty_and_throttle(self):
        import requests
        client = self.account._client()
        with patch('requests.request', side_effect=requests.Timeout()):
            with self.assertRaises(CloudError) as caught:
                client.send({})
            self.assertTrue(caught.exception.uncertain)
        with patch('requests.request') as call:
            call.return_value.ok = False
            call.return_value.status_code = 429
            call.return_value.json.return_value = {'error': {'code': 130429}}
            with self.assertRaises(CloudError) as caught:
                client.send({})
            self.assertTrue(caught.exception.retryable)
            self.assertFalse(caught.exception.uncertain)

    def test_form_composer_and_template_parameters(self):
        from odoo.tests import Form
        with Form(self.env['qing.whatsapp.compose'].with_user(self.operator)) as form:
            form.account_id = self.account
            form.number = self.conversation.number
            form.body = 'Form message'
        wizard = form.record
        result = wizard.action_send()
        self.assertEqual(result['res_id'], self.conversation.id)
        self.template.components_json = json.dumps([{'type': 'BODY', 'text': 'Hello {{1}}, order {{2}}'}])
        wizard = self.env['qing.whatsapp.compose'].with_user(self.operator).create({
            'account_id': self.account.id, 'number': self.conversation.number, 'kind': 'template',
            'template_id': self.template.id, 'parameter_values': 'Customer\nSO001'})
        self.assertEqual(wizard._template_parameters()[0]['parameters'][1]['text'], 'SO001')

    def test_unknown_cannot_be_manually_retried(self):
        message = self.enqueue()
        message.state = 'unknown'
        with self.assertRaises(UserError):
            message.with_user(self.operator).action_retry()

    def test_delayed_stop_is_not_lost(self):
        event = self.event(content={'body': 'STOP'})
        payload = dict(event.payload, timestamp=str(int((fields.Datetime.now() - timedelta(hours=1)).timestamp())))
        event.payload = payload
        event._process()
        consent = self.env['qing.whatsapp.consent'].search([('conversation_id', '=', self.conversation.id)], limit=1)
        self.assertEqual(consent.state, 'revoked')

    def test_template_media_and_file_upload(self):
        import base64
        self.template.components_json = json.dumps([{'type': 'HEADER', 'format': 'DOCUMENT'}])
        wizard = self.env['qing.whatsapp.compose'].with_user(self.operator).create({
            'account_id': self.account.id, 'number': self.conversation.number, 'kind': 'template',
            'template_id': self.template.id, 'upload_data': base64.b64encode(b'file content').decode(), 'upload_name': 'report.txt'})
        wizard.action_send()
        message = self.Message.search([('request_key', '=', wizard.request_key)])
        self.assertEqual(message.media_kind, 'document')
        with patch.object(CloudAPI, 'upload', return_value='media1'), patch.object(CloudAPI, 'send', return_value='wamid.media') as send:
            message._send_cloud()
        sent = send.call_args.args[0]
        self.assertEqual(sent['template']['components'][0]['parameters'][0]['document']['id'], 'media1')

    def test_template_title_is_searchable_without_changing_queued_messages(self):
        template = self.template.with_user(self.manager)
        self.assertEqual(template.display_name, 'test_order')
        message = self.Message.with_user(self.operator)._enqueue(
            self.conversation, 'template', [], request_key='template_title', template=self.template)
        template.title = '订单确认通知'
        self.assertEqual(template.display_name, '订单确认通知')
        self.assertEqual(template.status, 'APPROVED')
        self.assertEqual(message.template_snapshot['name'], 'test_order')
        self.assertEqual(template._prepare_payload([])['name'], 'test_order')
        message._preflight()

        Template = self.env['qing.whatsapp.template'].with_user(self.operator)
        for query in ('订单确认', 'test_order'):
            self.assertEqual(Template.name_search(query), [(template.id, '订单确认通知')])

    def test_template_sync_keeps_the_local_title(self):
        self.template.title = 'Local order notice'
        Template = self.env['qing.whatsapp.template']
        item = {'id': '100', 'name': 'test_order', 'language': 'en_US', 'status': 'APPROVED'}
        self.assertEqual(Template._sync_remote(self.account, item), self.template)
        self.assertEqual(self.template.title, 'Local order notice')
        other_language = Template._sync_remote(self.account, dict(item, id='101', language='zh_CN'))
        self.assertEqual(other_language.display_name, 'test_order')
        self.assertFalse(other_language.title)

    def test_queued_template_definition_is_frozen(self):
        message = self.Message.with_user(self.operator)._enqueue(self.conversation, 'template', [], request_key='frozen', template=self.template)
        self.template.components_json = '[{"type":"BODY","text":"Changed externally"}]'
        with self.assertRaises(UserError):
            message._preflight()

    def _hidden_number_event(self, uid, user_uid, kind='text', content=None, phone=None, **extra):
        value = {'id': uid, 'from_user_id': user_uid, 'timestamp': str(int(fields.Datetime.now().timestamp())),
                 'type': kind, kind: content or {'body': 'hi'}, **extra}
        if phone:
            value['from'] = phone
        return self.Event._receive(self.account, 'message', value)

    def test_hidden_number_uses_user_id(self):
        self._hidden_number_event('bsuid1', 'US.13491208655302741918')._process()
        conversation = self.env['qing.whatsapp.conversation'].search([
            ('account_id', '=', self.account.id), ('user_uid', '=', 'US.13491208655302741918')])
        self.assertEqual(len(conversation), 1)
        self.assertFalse(conversation.number)
        self.assertEqual(conversation.name, 'US.13491208655302741918')
        message = self.Message.with_user(self.operator)._enqueue(conversation, 'text', {'body': 'hi'}, request_key='bsuid-out')
        self.assertEqual(message.payload['recipient'], 'US.13491208655302741918')
        self.assertNotIn('to', message.payload)
        # A later message that shares the number completes the same conversation.
        self._hidden_number_event('bsuid2', 'US.13491208655302741918', phone='32499000111')._process()
        self.assertEqual(conversation.number, '32499000111')
        self.assertEqual(conversation.name, '32499000111')
        later = self.Message.with_user(self.operator)._enqueue(conversation, 'text', {'body': 'again'}, request_key='bsuid-out2')
        self.assertEqual(later.payload['to'], '32499000111')

    def test_known_number_gains_user_id(self):
        self._hidden_number_event('bsuid3', 'US.555000111', phone='32499000000')._process()
        self.assertEqual(self.conversation.user_uid, 'US.555000111')
        self.assertEqual(self.env['qing.whatsapp.conversation'].search_count([('account_id', '=', self.account.id)]), 1)

    def test_identity_change_follows_new_user_id(self):
        self._hidden_number_event('bsuid4', 'US.old0001')._process()
        conversation = self.env['qing.whatsapp.conversation'].search([('user_uid', '=', 'US.old0001')])
        self._hidden_number_event('bsuid5', 'US.new0002', kind='system', content={
            'type': 'user_changed_user_id', 'body': 'User changed from US.old0001 to US.new0002',
            'user_id': 'US.new0002', 'previous_user_id': 'US.old0001'})._process()
        self.assertEqual(conversation.user_uid, 'US.new0002')
        self.assertEqual(self.env['qing.whatsapp.conversation'].search_count([('user_uid', 'in', ['US.old0001', 'US.new0002'])]), 1)

    def test_identity_is_required(self):
        with self.assertRaises(ValidationError):
            self.env['qing.whatsapp.conversation']._find_or_create(self.account, False, user_uid='bad uid with spaces')

    def test_inbound_hook_runs_once_per_message(self):
        Model = self.registry['qing.whatsapp.message']
        with patch.object(Model, '_handle_inbound', autospec=True) as hook:
            self.event(uid='hook1')._process()
        hook.assert_called_once()
        self.assertEqual(hook.call_args.args[0].provider_uid, 'hook1')

    def test_reply_buttons_and_business_link(self):
        payload = reply_buttons('Choose', [('a', 'Shop'), ('b', 'Order again')])
        self.assertEqual(payload['action']['buttons'][1]['reply'], {'id': 'b', 'title': 'Order again'})
        message = self.conversation.with_user(self.operator)._queue_commerce_message(payload, 'buttons')
        self.assertEqual(message.payload['interactive']['type'], 'button')
        self.assertEqual(message.body, 'Choose\n[Shop] [Order again]')
        link = self.conversation.with_user(self.operator)._queue_commerce_message(
            shop_link('https://shop.example/b2b/wa/secret', 'Open it', 'Open'), 'link')
        self.assertNotIn('secret', link.body)
        tap = self.event(uid='tap1', kind='interactive', content={
            'type': 'button_reply', 'button_reply': {'id': 'a', 'title': 'Shop'}})
        tap._process()
        self.assertEqual(self.Message.search([('provider_uid', '=', 'tap1')]).body, 'Shop')
        for bad in ([], [('a', 'x')] * 2, [('a', 'x' * 21)], [('a', 'x')] * 4):
            with self.assertRaises(ValueError):
                reply_buttons('Choose', bad)
        with self.assertRaises(ValueError):
            shop_link('https://shop.example', 'Body', 'x' * 21)
        with self.assertRaises(ValidationError):
            self.account._wa_me_url('hello')
        self.account.display_number = '+34 600 000 001'
        self.assertEqual(self.account._wa_me_url('Link QB-1'), 'https://wa.me/34600000001?text=Link%20QB-1')
