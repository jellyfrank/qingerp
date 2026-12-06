from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from ..services.official_api import WechatError
from .common import create_account


@tagged('post_install', '-at_install')
class TestWeChatDelivery(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.account = create_account(cls.env)
        cls.partner = cls.env['res.partner'].create({'name': 'Notification fixture'})
        cls.follower = cls.env['qing.wechat.follower'].create({
            'account_id': cls.account.id, 'openid': 'fixture-openid', 'partner_id': cls.partner.id,
            'subscribed': True,
        })
        cls.binding = cls.env['qing.wechat.binding'].create({
            'account_id': cls.account.id, 'partner_id': cls.partner.id, 'follower_id': cls.follower.id,
            'expires_at': fields.Datetime.now() + timedelta(minutes=10),
            'state': 'confirmed', 'consented_at': fields.Datetime.now(),
        })

    def _receipt(self, msgid):
        message, duplicate = self.env['qing.wechat.message']._receive(self.account, {
            'ToUserName': 'gh_test', 'FromUserName': self.follower.openid, 'CreateTime': '1700000000',
            'MsgType': 'event', 'Event': 'TEMPLATESENDJOBFINISH', 'MsgID': msgid, 'Status': 'failed:system failed',
        })
        if not duplicate:
            message._process_inbound()
        return duplicate

    def test_different_receipts_in_same_second(self):
        Message = self.env['qing.wechat.message']
        sent = Message.create([{
            'account_id': self.account.id, 'follower_id': self.follower.id,
            'direction': 'out', 'msg_type': 'template', 'state': 'accepted',
            'remote_uid': 'tpl:' + uid, 'message_time': fields.Datetime.now(),
        } for uid in ('1001', '1002')])
        self.assertFalse(self._receipt('1001'))
        self.assertFalse(self._receipt('1002'))
        self.assertTrue(self._receipt('1001'))
        self.assertEqual(sent.mapped('state'), ['failed', 'failed'])

    def test_window_reservation_and_late_event(self):
        now = fields.Datetime.now()
        follower = self.follower
        follower._open_service_window(now, short=False)
        follower._reserve_replies(4)
        follower._open_service_window(now, short=False)
        follower._open_service_window(now - timedelta(seconds=10), short=False)
        follower._open_service_window(now, short=True)
        self.assertEqual((follower.service_remaining, follower.short_remaining), (1, 3))
        with self.assertRaises(ValidationError):
            follower._reserve_replies(2)
        follower._reserve_replies(1)
        self.assertFalse(follower.can_reply)

    def test_queue_retry_and_unknown(self):
        follower = self.follower
        follower._open_service_window(fields.Datetime.now(), short=False)
        Message = self.env['qing.wechat.message']
        for key, error, state in [('timeout', 'network', 'unknown'), ('busy', '-1', 'retry')]:
            queued = Message._enqueue(follower, 'text', key, 'Reply')
            self.assertEqual(Message._enqueue(follower, 'text', key, 'Reply'), queued)
            with patch.object(self.env.cr, 'commit'), patch.object(
                    type(queued), '_send_to_wechat', side_effect=WechatError(error)) as transport:
                queued._do_send()
                queued._do_send()
            transport.assert_called_once()
            self.assertEqual(queued.state, state)

    def test_scenario_respects_explicit_consent_and_opt_out(self):
        template = self.env['qing.wechat.template'].create({
            'account_id': self.account.id, 'name': 'Order confirmation', 'remote_uid': 'template-fixture',
            'content': 'Order: {{character_string1.DATA}}',
        })
        Scenario = self.env['qing.wechat.scenario']
        Scenario.create({'account_id': self.account.id, 'template_id': template.id, 'event': 'confirmed',
                         'active': True, 'field_sources': {'character_string1': 'order'}})
        self.binding.write({'disabled_scenarios': ['confirmed']})
        Scenario._notify('confirmed', 'event1', self.partner, self.account.company_id, values={'order': 'SO001'})
        self.assertFalse(self.follower.message_ids)
        self.binding.write({'disabled_scenarios': []})
        Scenario._notify('confirmed', 'event1', self.partner, self.account.company_id, values={'order': 'SO001'})
        Scenario._notify('confirmed', 'event1', self.partner, self.account.company_id, values={'order': 'SO001'})
        sent = self.follower.message_ids
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent.state, 'queued')
        self.follower._stop_notifications()
        self.assertEqual(sent.state, 'cancelled')

    def test_invitation_is_a_single_use_claim_and_does_not_grant_consent(self):
        Binding = self.env['qing.wechat.binding']
        other = self.env['qing.wechat.follower'].create({
            'account_id': self.account.id, 'openid': 'new-fixture', 'subscribed': True,
        })
        expiry = fields.Datetime.now() + timedelta(minutes=10)
        invite = Binding.create({
            'account_id': self.account.id, 'partner_id': self.partner.id, 'scene': 'qing-fixture', 'expires_at': expiry,
        })
        self.assertTrue(invite._claim(other))
        self.assertEqual(invite.state, 'pending')
        self.assertFalse(invite._can_notify('confirmed'))
        self.assertFalse(invite._claim(self.follower))
        invite._confirm()
        self.assertTrue(invite._can_notify('confirmed'))
        self.assertEqual(other.partner_id, self.partner)
        expired = Binding.create({
            'account_id': self.account.id, 'partner_id': self.partner.id, 'scene': 'qing-expired',
            'expires_at': fields.Datetime.now() - timedelta(minutes=1),
        })
        self.assertFalse(expired._claim(other))
