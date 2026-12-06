import time
from urllib.parse import urlencode

from odoo.tests import HttpCase, tagged

from wechatpy.crypto import WeChatCrypto

from .common import APP_ID, AES_KEY, ORIGINAL_ID, create_account, parse, sha1_signature, signed_query, text_xml


@tagged('post_install', '-at_install')
class TestCallback(HttpCase):
    def setUp(self):
        super().setUp()
        self.account = create_account(self.env)
        self.path = '/qing_wechat/callback/' + self.account.webhook_key
        Rule = self.env['qing.wechat.reply.rule']
        Rule.create({'name': 'Hours', 'account_id': self.account.id, 'trigger': 'keyword',
                     'keyword': '营业时间', 'reply_text': '9:00-18:00'})
        Rule.create({'name': 'Welcome', 'account_id': self.account.id, 'trigger': 'subscribe',
                     'reply_text': 'Welcome!'})

    def _post(self, body, **query):
        query = signed_query('Token123', **query) if 'signature' not in query else query
        self.env.flush_all()
        response = self.url_open(f'{self.path}?{urlencode(query)}', data=body,
                                 headers={'Content-Type': 'text/xml'})
        self.env.invalidate_all()
        return response

    def test_verification(self):
        query = signed_query('Token123', echostr='hello')
        response = self.url_open(f'{self.path}?{urlencode(query)}')
        self.assertEqual((response.status_code, response.text), (200, 'hello'))
        query['signature'] = '0' * 40
        self.assertEqual(self.url_open(f'{self.path}?{urlencode(query)}').status_code, 403)
        self.assertEqual(self.url_open('/qing_wechat/callback/unknown').status_code, 404)

    def test_keyword_reply_and_retry(self):
        response = self._post(text_xml('营业时间'))
        self.assertEqual(response.status_code, 200)
        reply = parse(response.content)
        self.assertEqual((reply['Content'], reply['ToUserName'], reply['FromUserName']),
                         ('9:00-18:00', 'oUser1', ORIGINAL_ID))
        self.assertEqual(self.account.original_id, ORIGINAL_ID)
        retry = self._post(text_xml('营业时间'))
        self.assertEqual(parse(retry.content)['Content'], '9:00-18:00')
        Message = self.env['qing.wechat.message']
        self.assertEqual(Message.search_count([('account_id', '=', self.account.id), ('direction', '=', 'in')]), 1)
        outbound = Message.search([('account_id', '=', self.account.id), ('direction', '=', 'out')])
        self.assertEqual(outbound.content, '9:00-18:00')
        follower = outbound.follower_id
        self.assertTrue(follower.last_interaction)
        self.assertEqual(follower.service_remaining, 5)

    def test_subscribe_event_and_no_rule(self):
        body = text_xml('', msg_type='event', sender='oUser2', Event='subscribe', EventKey='qrscene_expo')
        reply = parse(self._post(body).content)
        self.assertEqual(reply['Content'], 'Welcome!')
        follower = self.env['qing.wechat.follower'].search([('openid', '=', 'oUser2')])
        self.assertTrue(follower.subscribed)
        self.assertEqual(follower.qr_scene, 'expo')
        unsubscribe = text_xml('', msg_type='event', sender='oUser2', Event='unsubscribe', CreateTime=str(int(time.time()) + 1))
        self.assertEqual(self._post(unsubscribe).text, 'success')
        self.assertFalse(follower.subscribed)
        self.assertEqual(self._post(text_xml('hello', msg_id='2002')).text, 'success')

    def test_rejections(self):
        self._post(text_xml('hi', msg_id='3001'))
        self.assertEqual(self._post(text_xml('hi', msg_id='3002', to='gh_other')).status_code, 403)
        self.assertEqual(self._post(b'<xml><unclosed></xml>').status_code, 400)
        bad = signed_query('Token123')
        bad['signature'] = '0' * 40
        self.assertEqual(self._post(text_xml('hi', msg_id='3003'), **bad).status_code, 403)

    def test_safe_mode(self):
        self.account.message_mode = 'safe'
        crypto = WeChatCrypto('Token123', AES_KEY, APP_ID)
        query = signed_query('Token123', encrypt_type='aes')
        envelope = crypto.encrypt_message(text_xml('营业时间', msg_id='4001').decode(), query['nonce'], query['timestamp'])
        query['msg_signature'] = parse(envelope)['MsgSignature']
        response = self._post(envelope.encode(), **query)
        self.assertEqual(response.status_code, 200)
        outer = parse(response.content)
        self.assertEqual(outer['MsgSignature'], sha1_signature('Token123', outer['TimeStamp'], outer['Nonce'], outer['Encrypt']))
        reply = crypto.decrypt_message(response.content, outer['MsgSignature'], outer['TimeStamp'], outer['Nonce'])
        self.assertEqual(parse(reply)['Content'], '9:00-18:00')
        # Plain bodies are refused once the account requires encryption.
        self.assertEqual(self._post(text_xml('hi', msg_id='4002')).status_code, 403)
        query['msg_signature'] = '0' * 40
        self.assertEqual(self._post(envelope.encode(), **query).status_code, 403)

    def test_delivery_report_is_not_an_interaction(self):
        report = text_xml('', msg_type='event', sender='oUser9', Event='TEMPLATESENDJOBFINISH', MsgID='1', Status='success')
        self.assertEqual(self._post(report).text, 'success')
        follower = self.env['qing.wechat.follower'].search([('openid', '=', 'oUser9')])
        self.assertFalse(follower.last_interaction)
        self.assertFalse(follower.can_reply)
