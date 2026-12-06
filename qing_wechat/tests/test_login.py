from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from odoo.exceptions import AccessDenied
from odoo.tests import HttpCase, new_test_user, tagged

from odoo.addons.qing_wechat.services.official_api import OfficialAccountAPI

from .common import create_account


@tagged('post_install', '-at_install')
class TestLogin(HttpCase):
    def setUp(self):
        super().setUp()
        self.account = create_account(self.env)
        self.user = new_test_user(self.env, login='wechat_staff', password='wechat_staff_pw', groups='base.group_user')
        self.follower = self.env['qing.wechat.follower'].create({'account_id': self.account.id, 'openid': 'oStaff'})

    def _authorize(self, path):
        response = self.url_open(path, allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        location = urlparse(response.headers['Location'])
        self.assertEqual(location.hostname, 'open.weixin.qq.com')
        query = parse_qs(location.query)
        self.assertEqual(query['appid'], [self.account.app_id])
        self.assertEqual(query['scope'], ['snsapi_base'])
        return query['state'][0]

    def _callback(self, state, openid='oStaff'):
        with patch.object(OfficialAccountAPI, 'oauth_openid', return_value=openid):
            response = self.url_open(f'/qing_wechat/oauth/{self.account.id}?code=CODE1&state={state}',
                                     allow_redirects=False)
        self.env.invalidate_all()
        return response

    def _signed_in(self):
        response = self.url_open('/odoo', allow_redirects=False)
        return response.status_code == 200

    def test_bind_then_sign_in(self):
        self.authenticate('wechat_staff', 'wechat_staff_pw')
        state = self._authorize(f'/qing_wechat/bind/{self.account.id}')
        self.assertEqual(self._callback(state).status_code, 200)
        self.assertEqual(self.follower.user_id, self.user)

        self.logout()
        state = self._authorize(f'/qing_wechat/login/{self.account.id}?redirect=/odoo/action-base.action_partner_form')
        response = self._callback(state)
        self.assertEqual(response.status_code, 303)
        self.assertIn('/odoo/action-base.action_partner_form', response.headers['Location'])
        self.assertTrue(self._signed_in())
        log = self.env['qing.login.log'].search([('user_id', '=', self.user.id)], limit=1)
        self.assertTrue(log.success)
        self.assertFalse(self.follower.sudo().login_token_hash, 'the sign-in token is single use')

    def test_rejected_sign_ins(self):
        self.follower.user_id = self.user
        # A state from another session or an unbound follower never signs anyone in.
        self.assertEqual(self._callback('forged').status_code, 400)
        state = self._authorize(f'/qing_wechat/login/{self.account.id}')
        self.assertEqual(self._callback(state, openid='oStranger').status_code, 403)
        self.assertFalse(self._signed_in())
        # The company IP whitelist of Qing Base also applies to WeChat sign-in.
        self.user.company_id.write({'qing_login_ip_whitelist_enabled': True, 'qing_login_ip_whitelist': '10.0.0.1'})
        state = self._authorize(f'/qing_wechat/login/{self.account.id}')
        self.assertEqual(self._callback(state).status_code, 403)
        self.assertFalse(self._signed_in())
        # Redirects stay inside the database.
        self.user.company_id.qing_login_ip_whitelist_enabled = False
        state = self._authorize(f'/qing_wechat/login/{self.account.id}?redirect=//evil.example/x')
        location = self._callback(state).headers['Location']
        self.assertNotIn('evil.example', location)

    def test_token_not_accepted_over_rpc(self):
        self.follower.user_id = self.user
        token = self.follower._issue_login_token()
        credential = {'type': 'qing_wechat', 'login': 'wechat_staff', 'token': token, 'account_id': self.account.id}
        with self.assertRaises(AccessDenied):
            self.env['res.users'].authenticate(credential, {'interactive': False})
