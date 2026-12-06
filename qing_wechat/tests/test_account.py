from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import Form, TransactionCase, tagged

from odoo.addons.qing_wechat.services.official_api import OfficialAccountAPI, WechatError

from .common import create_account


@tagged('post_install', '-at_install')
class TestAccount(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.account = create_account(cls.env)
        cls.Menu = cls.env['qing.wechat.menu']

    def test_new_account_form_generates_token(self):
        Account = self.env['qing.wechat.account']
        first_token = Form(Account).token
        second_token = Form(Account).token
        self.assertRegex(first_token, r'^[A-Za-z0-9]{32}$')
        self.assertRegex(second_token, r'^[A-Za-z0-9]{32}$')
        self.assertNotEqual(first_token, second_token)

    def test_configuration_checks(self):
        if self.env['qing.wechat.account']._qing_wechat_account_limit():
            with self.assertRaises(ValidationError):
                create_account(self.env, app_id='wx0123456789abcdee')  # second account in the community edition
        with self.assertRaises(ValidationError):
            self.account.token = 'bad token!'
        with self.assertRaises(ValidationError):
            self.account.write({'encoding_aes_key': False, 'message_mode': 'safe'})
        self.assertIn('/qing_wechat/callback/' + self.account.webhook_key, self.account.callback_url)

    def test_menu_payload_and_limits(self):
        shop = self.Menu.create({'account_id': self.account.id, 'name': '商城', 'menu_type': 'submenu', 'sequence': 1})
        self.Menu.create({'account_id': self.account.id, 'parent_id': shop.id, 'name': '我的订单',
                          'menu_type': 'view', 'url': '/my/orders', 'login': True})
        self.Menu.create({'account_id': self.account.id, 'parent_id': shop.id, 'name': '官网',
                          'menu_type': 'view', 'url': 'https://www.qingsolution.com'})
        self.Menu.create({'account_id': self.account.id, 'name': '联系', 'menu_type': 'click', 'key': 'CONTACT', 'sequence': 2})
        payload = self.Menu._payload(self.account)
        self.assertEqual([button['name'] for button in payload['button']], ['商城', '联系'])
        orders, site = payload['button'][0]['sub_button']
        self.assertIn(f'/qing_wechat/login/{self.account.id}?redirect=%2Fmy%2Forders', orders['url'])
        self.assertEqual(site['url'], 'https://www.qingsolution.com')
        self.assertEqual(payload['button'][1], {'type': 'click', 'name': '联系', 'key': 'CONTACT'})
        with self.assertRaises(ValidationError):
            self.Menu.create({'account_id': self.account.id, 'name': '太长的一级菜单名', 'key': 'X'})
        with self.assertRaises(ValidationError):
            self.Menu.create({'account_id': self.account.id, 'name': '外链', 'menu_type': 'view',
                              'url': 'https://evil.example', 'login': True})
        with self.assertRaises(ValidationError):
            self.Menu.create({'account_id': self.account.id, 'parent_id': self.Menu.search([('key', '=', 'CONTACT')]).id,
                              'name': '子', 'key': 'Y'})
        self.Menu.create({'account_id': self.account.id, 'name': '三', 'key': 'THREE'})
        with self.assertRaises(ValidationError):
            self.Menu.create({'account_id': self.account.id, 'name': '四', 'key': 'FOUR'})
        with patch.object(OfficialAccountAPI, 'create_menu') as create_menu:
            self.account.action_publish_menu()
        self.assertEqual(len(create_menu.call_args.args[0]['button']), 3)

    def test_follower_sync(self):
        stale = self.env['qing.wechat.follower'].create({'account_id': self.account.id, 'openid': 'oGone', 'subscribed': True})
        infos = {'oA': {'openid': 'oA', 'subscribe': 1, 'subscribe_time': 1700000000,
                        'subscribe_scene': 'ADD_SCENE_QR_CODE', 'remark': 'VIP', 'language': 'zh_CN'},
                 'oB': {'openid': 'oB', 'subscribe': 1, 'unionid': 'u-b', 'subscribe_scene': 'UNKNOWN'}}
        with patch.object(OfficialAccountAPI, 'follower_page', return_value=(['oA', 'oB'], '')), \
                patch.object(OfficialAccountAPI, 'follower_info', side_effect=lambda ids: [infos[i] for i in ids]):
            self.account.action_sync_followers()
        followers = self.env['qing.wechat.follower'].search([('account_id', '=', self.account.id)])
        by_openid = {follower.openid: follower for follower in followers}
        self.assertEqual(by_openid['oA'].display_name, 'VIP')
        self.assertEqual(by_openid['oA'].subscribe_scene, 'ADD_SCENE_QR_CODE')
        self.assertFalse(by_openid['oB'].subscribe_scene)
        self.assertEqual(by_openid['oB'].unionid, 'u-b')
        self.assertFalse(stale.subscribed)
        self.assertEqual(self.account.follower_count, 2)
        by_openid['oA'].action_create_partner()
        self.assertEqual(by_openid['oA'].partner_id.name, 'VIP')

    def test_compose(self):
        follower = self.env['qing.wechat.follower'].create({
            'account_id': self.account.id, 'openid': 'oC', 'subscribed': True,
            'last_interaction': fields.Datetime.now() - timedelta(hours=1)})
        compose = self.env['qing.wechat.compose'].create({'follower_id': follower.id, 'content': '您好'})
        follower._open_service_window(fields.Datetime.now(), short=False)
        with patch.object(OfficialAccountAPI, 'send_text') as send_text:
            compose.action_send()
        send_text.assert_not_called()
        self.assertEqual(follower.message_ids.state, 'queued')
        self.assertEqual(follower.service_remaining, 4)
        follower.service_until = fields.Datetime.now() - timedelta(hours=1)
        with self.assertRaises(ValidationError):
            compose.action_send()
