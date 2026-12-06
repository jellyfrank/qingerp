import json
import secrets
from unittest.mock import patch

import requests

from odoo import fields
from odoo.tests import TransactionCase, tagged

from odoo.addons.qing_wechat.services.official_api import WechatError

from .common import create_account, parse


def _response(data):
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps(data).encode()
    response.headers['Content-Type'] = 'application/json'
    return response


@tagged('post_install', '-at_install')
class TestSdkGlue(TransactionCase):
    def test_token_shared_through_account_and_refreshed(self):
        account = create_account(self.env)
        tokens, calls = iter(['token-1', 'token-2']), []

        def fake_get(session, url, params=None, **kwargs):
            calls.append('token')
            return _response({'access_token': next(tokens), 'expires_in': 7200})

        def fake_request(session, method, url, params=None, **kwargs):
            calls.append(url.rsplit('/', 1)[-1])
            if params['access_token'] == 'token-1':
                return _response({'errcode': 40001, 'errmsg': 'invalid credential'})
            return _response({'errcode': 0, 'errmsg': 'ok'})
        with patch.object(requests.Session, 'get', fake_get), patch.object(requests.Session, 'request', fake_request):
            account._api().delete_menu()
            # A new client, as in another worker, reuses the token stored on the account.
            account._api().delete_menu()
        self.assertEqual(calls, ['token', 'delete', 'token', 'delete', 'delete'])
        self.assertEqual(account.sudo().access_token, 'token-2')
        self.assertGreater(account.sudo().access_token_expiry, fields.Datetime.now())
        account.app_secret = 'rotated'
        self.assertFalse(account.sudo().access_token)

    def test_errors_are_normalized(self):
        account = create_account(self.env)
        account.sudo().write({'access_token': secrets.token_hex(8), 'access_token_expiry': '2999-01-01 00:00:00'})

        def failing(session, method, url, **kwargs):
            raise requests.ConnectionError()
        with patch.object(requests.Session, 'request', failing), self.assertRaises(WechatError) as caught:
            account._api().delete_menu()
        self.assertEqual(caught.exception.code, 'network')
        with patch.object(requests.Session, 'request', lambda *a, **k: _response({'errcode': 45015, 'errmsg': 'late'})), \
                self.assertRaises(WechatError) as caught:
            account._api().send_text('oX', 'hi')
        self.assertEqual((caught.exception.code, caught.exception.message), ('45015', 'late'))

    def test_xml_entities_are_not_expanded(self):
        hostile = b'<?xml version="1.0"?><!DOCTYPE xml [<!ENTITY x SYSTEM "file:///etc/passwd">]><xml><Content>&x;</Content></xml>'
        try:
            content = parse(hostile).get('Content', '')
        except ValueError:
            content = ''
        self.assertNotIn('root:', content)
        with self.assertRaises(ValueError):
            parse(b'<root/>')
