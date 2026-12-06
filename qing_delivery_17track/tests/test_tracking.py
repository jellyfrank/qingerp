from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from ..models.delivery_tracking import NOTIFY_GROUP_PARAMETER, TOKEN_PARAMETER
from ..services import client as track17
from ..services.client import Track17Error
from .common import MODELS, Track17Common, rejected, track_item

SETTINGS = 'odoo.addons.qing_delivery_17track.wizard.res_config_settings'


@tagged('post_install', '-at_install')
class TestShipmentTracking(Track17Common):
    def test_transfer_numbers_become_tracking_records(self):
        picking = self._picking('QINGTEST0001CN, QINGTEST0002CN,0,QINGTEST0001CN')
        trackings = picking.track17_tracking_ids
        self.assertEqual(set(trackings.mapped('name')), {'QINGTEST0001CN', 'QINGTEST0002CN'})
        self.assertEqual(trackings.carrier_id, self.china_post)
        self.assertFalse(any(trackings.mapped('manual')))
        self.assertEqual(picking.track17_state, 'pending')
        self.register.assert_not_called()

        picking.carrier_tracking_ref = 'QINGTEST0002CN'
        self.assertEqual(picking.track17_tracking_ids.mapped('name'), ['QINGTEST0002CN'])
        dropped = self.Tracking.with_context(active_test=False).search([('name', '=', 'QINGTEST0001CN')])
        self.assertFalse(dropped.active)

        picking.carrier_tracking_ref = 'QINGTEST0001CN'
        self.assertEqual(picking.track17_tracking_ids, dropped)
        self.assertTrue(dropped.active)

        picking.carrier_tracking_ref = 'N/A'
        self.assertFalse(picking.track17_tracking_ids)
        self.assertEqual(picking.action_track17_refresh()['params']['type'], 'warning')
        picking.carrier_tracking_ref = 'QINGTEST0001CN'
        picking.unlink()
        self.assertFalse(dropped.active)

        untracked = self.method.copy({'name': 'Plain method', 'track17_enabled': False})
        plain = self._picking('QINGTEST0003CN', carrier=untracked)
        self.assertFalse(plain.track17_tracking_ids)
        untracked.track17_enabled = True
        self.assertEqual(plain.track17_tracking_ids.mapped('name'), ['QINGTEST0003CN'])

    def test_manual_number_is_validated_unique_and_kept(self):
        tracking = self.Tracking.create({'name': ' QINGTEST0001CN '})
        self.assertEqual(tracking.name, 'QINGTEST0001CN')
        self.assertTrue(tracking.manual)
        self.assertEqual(tracking.tracking_url, 'https://t.17track.net/en#nums=QINGTEST0001CN')
        with self.assertRaises(ValidationError):
            self.Tracking.create({'name': 'bad number!'})
        with mute_logger('odoo.sql_db'), self.assertRaises(Exception), self.cr.savepoint():
            self.Tracking.create({'name': 'QINGTEST0001CN'})
        tracking._track17_archive_unused()
        self.assertTrue(tracking.active)

    def test_refresh_registers_then_stores_status_and_route(self):
        picking = self._picking('QINGTEST0001CN')
        tracking = picking.track17_tracking_ids
        self.register.side_effect = lambda items: ([{'number': 'QINGTEST0001CN', 'carrier': 100003}], [])
        self.info.return_value = ([track_item('QINGTEST0001CN', carrier=100003)], [])

        action = picking.action_track17_refresh()

        self.assertEqual(action['params']['type'], 'success')
        self.assertEqual(self.register.call_args.args[0], [
            {'number': 'QINGTEST0001CN', 'tag': str(tracking.id), 'carrier': 3011}])
        self.assertEqual(self.info.call_args.args[0], [{'number': 'QINGTEST0001CN', 'carrier': 100003}])
        self.assertTrue(tracking.registered)
        self.assertEqual(tracking.carrier_id, self.fedex)
        self.assertIn('FedEx', picking.message_ids[0].body)
        self.assertEqual(tracking.state, 'in_transit')
        self.assertEqual(tracking.sub_state, 'in_transit_departure')
        self.assertEqual(tracking.latest_event, 'Departed from sorting center')
        self.assertEqual(tracking.latest_location, 'Shanghai')
        self.assertEqual(tracking.latest_event_date, datetime(2026, 11, 20, 8, 30))
        self.assertEqual(tracking.picked_up_date, datetime(2026, 11, 19, 2, 0))
        self.assertFalse(tracking.delivered_date)
        self.assertTrue(tracking.last_sync)
        self.assertEqual(picking.track17_state, 'in_transit')
        detail = tracking.with_context(tz='Asia/Shanghai').detail.splitlines()
        self.assertEqual(detail, [
            '2026-11-20 16:30 Departed from sorting center (Shanghai)', '2026-11-19 10:00 Picked up (Qingdao)'])
        self.assertEqual(picking.with_context(tz='Asia/Shanghai').track17_detail.splitlines(), detail)

    def test_unknown_number_is_registered_again_and_no_info_is_not_an_error(self):
        tracking = self.Tracking.create({'name': 'QINGTEST0001CN', 'carrier_id': self.china_post.id})
        tracking.write({'registered': True})
        self.info.side_effect = [
            ([], [rejected('QINGTEST0001CN', track17.ERROR_NOT_REGISTERED)]),
            ([], [rejected('QINGTEST0001CN', track17.ERROR_NO_TRACKING_INFO)]),
        ]
        self.register.side_effect = lambda items: ([], [rejected(items[0]['number'], track17.ERROR_ALREADY_REGISTERED)])

        tracking.action_track17_refresh()

        self.assertEqual(self.register.call_count, 1)
        self.assertEqual(self.info.call_count, 2)
        self.assertTrue(tracking.registered)
        self.assertFalse(tracking.error_message)
        self.assertEqual(tracking.state, 'pending')
        self.assertTrue(tracking.last_sync)

    def test_failures_are_kept_with_their_first_date_and_cleared_on_success(self):
        tracking = self.Tracking.create({'name': 'QINGTEST0001CN'})
        self.register.side_effect = Track17Error('register: HTTP 503')
        action = tracking.action_track17_refresh()
        self.assertEqual(action['params']['type'], 'warning')
        self.assertEqual(tracking.error_message, 'register: HTTP 503')
        first = tracking.error_date
        self.assertTrue(first)
        self.info.assert_not_called()

        tracking.error_date = first - timedelta(days=2)
        self.register.side_effect = self._accept_all
        self.info.return_value = ([], [rejected('QINGTEST0001CN', -18019910, 'The carrier code is incorrect')])
        tracking._track17_refresh()
        self.assertEqual(tracking.error_message, 'The carrier code is incorrect')
        self.assertEqual(tracking.error_date, first - timedelta(days=2))

        self.info.return_value = ([track_item('QINGTEST0001CN')], [])
        tracking._track17_refresh()
        self.assertFalse(tracking.error_message)
        self.assertFalse(tracking.error_date)

        self.info.return_value = ([], [])
        tracking._track17_refresh()
        self.assertIn('no result', tracking.error_message)

        self.env['res.lang']._activate_lang('zh_CN')
        self.env.company.partner_id.lang = 'zh_CN'
        tracking.last_sync = False
        with patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60):
            self.Tracking._cron_track17_sync()
        self.assertEqual(tracking.error_message, '17TRACK 没有返回这个运单号的结果。')

    def test_required_carrier_details_come_from_the_recipient(self):
        self.parameters.return_value = [
            {'parameter': 'phone_number_last_4', 'required': True},
            {'parameter': 'postal_code', 'required': False},
            {'parameter': 'destination_country', 'required': False},
            {'parameter': 'number_type', 'required': False},
        ]
        picking = self._picking('QINGTEST0001CN')
        tracking = picking.track17_tracking_ids
        tracking._track17_refresh()
        self.assertEqual(self.register.call_args.args[0], [{
            'number': 'QINGTEST0001CN', 'tag': str(tracking.id), 'carrier': 3011,
            'phone_number_last_4': '2233', 'destination_postal_code': '28001', 'destination_country': 'ES',
        }])

        anonymous = self.env['res.partner'].create({'name': 'No phone'})
        other = self._picking('QINGTEST0002CN', partner=anonymous).track17_tracking_ids
        self.register.reset_mock()
        other._track17_refresh()
        self.register.assert_not_called()
        self.assertIn('phone_number_last_4', other.error_message)
        self.assertFalse(other.registered)

        other.partner_id = self.partner
        other._track17_refresh()
        self.assertEqual(self.register.call_args.args[0][0]['phone_number_last_4'], '2233')

    def test_transfer_shows_the_least_advanced_parcel_or_the_problem(self):
        picking = self._picking('QINGTEST0001CN,QINGTEST0002CN')
        second, first = picking.track17_tracking_ids.sorted('name')
        delivered = '2026-11-25T10:00:00Z'
        self.info.return_value = ([
            track_item(first.name, 'Delivered', 'Delivered_Other', delivered=delivered),
            track_item(second.name),
        ], [])
        picking.action_track17_refresh()
        self.assertEqual(first.state, 'delivered')
        self.assertEqual(first.delivered_date, datetime(2026, 11, 25, 10))
        self.assertEqual(picking.track17_state, 'in_transit')
        self.assertFalse(picking.track17_delivered_date)
        self.assertIn(first.name, picking.track17_detail)
        self.assertIn(second.name, picking.track17_detail)

        first._track17_apply(track17.parse_track_info(track_item(first.name, 'Exception', 'Exception_Returning')))
        self.assertEqual(picking.track17_state, 'exception')
        self.assertEqual(first.sub_state, 'exception_returning')

        later = '2026-11-26T09:00:00Z'
        first._track17_apply(track17.parse_track_info(
            track_item(first.name, 'Delivered', 'Delivered_Other', delivered=delivered)))
        self.assertEqual(picking.track17_state, 'in_transit')
        second._track17_apply(track17.parse_track_info(
            track_item(second.name, 'Delivered', 'Delivered_Other', delivered=later)))
        self.assertEqual(picking.track17_state, 'delivered')
        self.assertEqual(picking.track17_delivered_date, datetime(2026, 11, 26, 9))
        found = self.env['stock.picking'].search([('track17_state', '=', 'delivered'), ('id', '=', picking.id)])
        self.assertEqual(found, picking)

    def test_changing_carrier_or_number_registers_again(self):
        tracking = self.Tracking.create({'name': 'QINGTEST0001CN', 'carrier_id': self.china_post.id})
        self.info.return_value = ([track_item('QINGTEST0001CN')], [])
        tracking._track17_refresh()
        self.assertTrue(tracking.registered)

        tracking.carrier_id = self.fedex
        self.assertFalse(tracking.registered)
        self.assertFalse(tracking.last_sync)
        self.assertEqual(tracking.state, 'in_transit')

        tracking.name = 'QINGTEST0002CN'
        self.assertEqual(tracking.state, 'pending')
        self.assertFalse(tracking.events)
        self.assertFalse(tracking.latest_event)

    def test_scheduler_batches_and_skips_finished_numbers(self):
        self.Tracking.search([]).write({'active': False})
        trackings = self.Tracking.create([{'name': f'QINGBULK{index:04d}CN'} for index in range(45)])
        finished = trackings[:2]
        finished[0].write({'state': 'delivered'})
        finished[1].write({'stopped': True})
        recent = trackings[2]
        recent.write({'registered': True, 'last_sync': fields.Datetime.now() - timedelta(hours=1)})
        old = trackings[3]
        old.write({'registered': True, 'last_sync': fields.Datetime.now() - timedelta(hours=30)})
        self.info.side_effect = lambda items: ([track_item(item['number']) for item in items], [])

        with patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60) as progress:
            self.Tracking._cron_track17_sync()

        due = trackings - finished - recent
        self.assertEqual(len(due), 42)
        self.assertEqual([len(call.args[0]) for call in self.info.call_args_list], [40, 2])
        self.assertEqual(sum(len(call.args[0]) for call in self.register.call_args_list), 41)
        self.assertEqual(set(due.mapped('state')), {'in_transit'})
        self.assertEqual(recent.state, 'pending')
        self.assertEqual(progress.call_args.kwargs['remaining'], 0)

        self.info.reset_mock()
        with patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60):
            self.Tracking._cron_track17_sync()
        self.info.assert_not_called()

        self.env['ir.config_parameter'].sudo().set_str(TOKEN_PARAMETER, '')
        old.last_sync = False
        self.Tracking._cron_track17_sync()
        self.info.assert_not_called()

    def test_alert_group_is_told_once_per_failure(self):
        group = self.env['res.groups'].create({'name': 'Tracking alerts'})
        self.manager.group_ids = [Command.link(group.id)]
        self.env['ir.config_parameter'].sudo().set_int(NOTIFY_GROUP_PARAMETER, group.id)
        self.Tracking.search([]).write({'active': False})
        tracking = self.Tracking.create({'name': 'QINGTEST0001CN'})
        self.register.side_effect = Track17Error('register: HTTP 503')
        self.env['res.lang']._activate_lang('zh_CN')
        self.env.company.partner_id.lang = 'zh_CN'

        thread = type(self.env['mail.thread'])
        with patch.object(type(self.env['ir.cron']), '_commit_progress', return_value=60), \
                patch.object(thread, 'message_notify') as notify:
            self.Tracking._cron_track17_sync()
            self.assertEqual(notify.call_count, 1)
            self.assertEqual(notify.call_args.kwargs['partner_ids'], self.manager.partner_id.ids)
            self.assertIn('QINGTEST0001CN', notify.call_args.kwargs['body'])
            self.assertIn('HTTP 503', notify.call_args.kwargs['body'])
            self.assertEqual(notify.call_args.kwargs['subject'], '有运单号无法同步，需要处理')
            self.assertTrue(tracking.error_notified)

            tracking.last_sync = False
            self.Tracking._cron_track17_sync()
            self.assertEqual(notify.call_count, 1)

            self.register.side_effect = self._accept_all
            self.info.return_value = ([track_item('QINGTEST0001CN')], [])
            tracking.last_sync = False
            self.Tracking._cron_track17_sync()
            self.assertFalse(tracking.error_notified)

    def test_push_notification_updates_and_stops(self):
        tracking = self.Tracking.create({'name': 'QINGTEST0001CN'})
        archived = self.Tracking.create({'name': 'QINGTEST0002CN', 'active': False})
        data = track_item('QINGTEST0001CN', 'OutForDelivery', 'OutForDelivery_Other')
        self.assertTrue(self.Tracking._track17_webhook('TRACKING_UPDATED', data))
        self.assertEqual(tracking.state, 'out_for_delivery')
        self.assertTrue(tracking.registered)
        self.assertEqual(tracking.carrier_id, self.china_post)
        self.assertTrue(self.Tracking._track17_webhook('TRACKING_UPDATED', track_item('QINGTEST0002CN')))
        self.assertEqual(archived.state, 'in_transit')
        self.assertTrue(self.Tracking._track17_webhook('TRACKING_STOPPED', {'number': 'QINGTEST0001CN', 'carrier': 3011}))
        self.assertTrue(tracking.stopped)
        self.assertFalse(self.Tracking._track17_webhook('TRACKING_UPDATED', track_item('NOBODY00000CN')))
        self.assertFalse(self.Tracking._track17_webhook('TRACKING_UPDATED', {'number': 'QINGTEST0001CN'}))
        self.assertFalse(self.Tracking._track17_webhook('OTHER', data))

    def test_stop_following_deletes_and_archives(self):
        tracking = self.Tracking.create({'name': 'QINGTEST0001CN'})
        tracking._track17_refresh()
        tracking.with_user(self.manager).action_track17_remove()
        self.assertEqual(self.delete.call_args.args[0], [{'number': 'QINGTEST0001CN'}])
        self.assertFalse(tracking.active)
        self.assertFalse(tracking.registered)

        other = self.Tracking.create({'name': 'QINGTEST0002CN'})
        other._track17_refresh()
        clerk = new_test_user(self.env, login='track17_clerk', groups='stock.group_stock_user')
        with self.assertRaises(AccessError):
            other.with_user(clerk).action_track17_remove()
        self.delete.side_effect = Track17Error('deletetrack: HTTP 500')
        with self.assertRaises(UserError):
            other.action_track17_remove()
        self.assertTrue(other.active)

    def test_missing_key_and_connection_test(self):
        settings = self.env['res.config.settings'].create({'track17_token': f'  {self.env["ir.config_parameter"].sudo().get_str(TOKEN_PARAMETER)} '})
        self.assertTrue(settings.track17_webhook_url.endswith('/qing_delivery_17track/webhook'))
        quota = {'quota_total': 1000, 'quota_remain': 990}
        with patch(f'{SETTINGS}.Track17Client.get_quota', return_value=quota):
            action = settings.action_track17_test()
        self.assertIn('990', action['params']['message'])
        with patch(f'{SETTINGS}.Track17Client.get_quota', side_effect=Track17Error('getquota: Invalid key')):
            with self.assertRaisesRegex(UserError, 'Invalid key'):
                settings.action_track17_test()

        self.env['ir.config_parameter'].sudo().set_str(TOKEN_PARAMETER, '')
        tracking = self.Tracking.create({'name': 'QINGTEST0001CN'})
        with self.assertRaises(UserError):
            tracking.action_track17_refresh()

    def test_access_follows_company_and_role(self):
        tracking = self.Tracking.create({'name': 'QINGTEST0001CN'})
        employee = new_test_user(self.env, login='track17_employee', groups='base.group_user')
        self.assertEqual(tracking.with_user(employee).state, 'pending')
        with self.assertRaises(AccessError):
            tracking.with_user(employee).write({'ship_date': '2026-11-20'})
        with self.assertRaises(AccessError):
            self.Tracking.with_user(employee).create({'name': 'QINGTEST0002CN'})

        company = self.env['res.company'].create({'name': 'Tracking other company'})
        foreign = self.Tracking.create({'name': 'QINGTEST0001CN', 'company_id': company.id})
        self.assertNotIn(foreign, self.Tracking.with_user(self.manager).search([('name', '=', 'QINGTEST0001CN')]))
        with self.assertRaises(AccessError):
            foreign.with_user(self.manager).read(['state'])
        # A push notification updates the number in every company that follows it.
        self.Tracking._track17_webhook('TRACKING_UPDATED', track_item('QINGTEST0001CN'))
        self.assertEqual((tracking | foreign).mapped('state'), ['in_transit', 'in_transit'])

        with self.assertRaises(ValidationError):
            self.env['qing.delivery.tracking.carrier'].create({'code': 'AB12', 'name': 'Bad code'})
        created = self.env['qing.delivery.tracking.carrier']._track17_from_code(99999901)
        self.assertEqual(created.code, '99999901')
        self.assertEqual(self.env['qing.delivery.tracking.carrier']._track17_from_code('99999901'), created)
