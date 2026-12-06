import hashlib
from datetime import datetime
from unittest.mock import MagicMock, patch

from odoo.tests import BaseCase, tagged
from odoo.tools import mute_logger

from ..services import client as track17
from ..services.client import Track17Client, Track17Error

CLIENT = 'odoo.addons.qing_delivery_17track.services.client'
TOKEN = 'TESTKEY-0123456789'


def _response(status, body=None, headers=None):
    response = MagicMock()
    response.status_code = status
    response.ok = 200 <= status < 300
    response.headers = headers or {}
    if body is None:
        response.json.side_effect = ValueError('no json')
    else:
        response.json.return_value = body
    return response


@tagged('post_install', '-at_install')
class TestTrack17Client(BaseCase):
    def test_signature_is_sha256_of_body_slash_key(self):
        raw = b'{"event":"TRACKING_UPDATED","data":{"number":"RR123456789CN"}}'
        sign = hashlib.sha256(raw + b'/' + TOKEN.encode()).hexdigest()
        self.assertTrue(track17.verify_signature(raw, sign, TOKEN))
        self.assertTrue(track17.verify_signature(raw, sign.upper(), TOKEN))
        self.assertFalse(track17.verify_signature(raw + b' ', sign, TOKEN))
        self.assertFalse(track17.verify_signature(raw, sign, 'other-key'))
        self.assertFalse(track17.verify_signature(raw, None, TOKEN))
        self.assertFalse(track17.verify_signature(raw, sign, ''))

    def test_event_time_is_converted_to_utc(self):
        self.assertEqual(track17.parse_time({'time_utc': '2026-11-20T08:30:00Z'}), datetime(2026, 11, 20, 8, 30))
        self.assertEqual(track17.parse_time({'time_iso': '2026-11-20T16:30:00+08:00'}), datetime(2026, 11, 20, 8, 30))
        self.assertIsNone(track17.parse_time({'time_iso': '2026-11-20T16:30:00'}))
        self.assertIsNone(track17.parse_time({'time_utc': 'not a date'}))

    def test_track_info_merges_providers_newest_first(self):
        item = {'number': 'RR123456789CN', 'carrier': 3011, 'track_info': {
            'latest_status': {'status': 'Delivered', 'sub_status': 'Delivered_Other'},
            'latest_event': {'time_utc': '2026-11-25T10:00:00Z', 'description': 'Delivered', 'location': 'Madrid'},
            'milestone': [{'key_stage': 'PickedUp', 'time_utc': '2026-11-19T02:00:00Z'},
                          {'key_stage': 'Delivered', 'time_utc': '2026-11-25T10:00:00Z'}],
            'tracking': {'providers': [
                {'events': [{'time_utc': '2026-11-19T02:00:00Z', 'description': 'Picked up'}]},
                {'events': [{'time_utc': '2026-11-25T10:00:00Z', 'description': 'Delivered'},
                            {'time_raw': {'date': '2026-11-24', 'time': '09:00'}, 'description': 'Arrived'}]},
            ]},
        }}
        info = track17.parse_track_info(item)
        self.assertEqual(info['status'], 'Delivered')
        self.assertEqual(info['delivered'], datetime(2026, 11, 25, 10))
        self.assertEqual([event['description'] for event in info['events']], ['Delivered', 'Picked up', 'Arrived'])
        self.assertEqual(info['events'][2]['time_text'], '2026-11-24 09:00')
        self.assertIsNone(track17.parse_track_info({'number': 'RR123456789CN'}))

    def test_rate_limited_request_is_retried(self):
        accepted = {'code': 0, 'data': {'accepted': [{'number': 'RR123456789CN', 'carrier': 3011}], 'rejected': []}}
        with patch(f'{CLIENT}.requests.post', side_effect=[
            _response(429, headers={'Retry-After': '120'}), _response(200, accepted),
        ]) as post, patch(f'{CLIENT}.time.sleep') as sleep:
            result = Track17Client(TOKEN).register([{'number': 'RR123456789CN'}])
        self.assertEqual(result, ([{'number': 'RR123456789CN', 'carrier': 3011}], []))
        self.assertEqual(post.call_count, 2)
        self.assertEqual(post.call_args.kwargs['headers']['17token'], TOKEN)
        self.assertTrue(post.call_args.args[0].endswith('/track/v2.4/register'))
        # Retry-After is honoured but capped so a worker is never blocked for minutes.
        self.assertIn(track17.MAX_RETRY_DELAY, [call.args[0] for call in sleep.call_args_list])

    def test_request_errors_never_expose_the_key(self):
        client = Track17Client(TOKEN)
        invalid_key = {'code': -18010002, 'data': {'errors': [{'code': -18010002, 'message': 'Invalid key'}]}}
        with patch(f'{CLIENT}.requests.post', return_value=_response(401, invalid_key)), \
                patch(f'{CLIENT}.time.sleep'):
            with self.assertRaisesRegex(Track17Error, 'Invalid key') as raised:
                client.get_quota()
        self.assertNotIn(TOKEN, str(raised.exception))
        error = track17.requests.ConnectionError(f'https://api.17track.net?token={TOKEN}')
        with patch(f'{CLIENT}.requests.post', side_effect=error), patch(f'{CLIENT}.time.sleep'):
            with self.assertRaises(Track17Error) as raised:
                client.register([{'number': 'RR123456789CN'}])
        self.assertNotIn(TOKEN, str(raised.exception))
        with patch(f'{CLIENT}.requests.post', return_value=_response(502)), patch(f'{CLIENT}.time.sleep'):
            with self.assertRaisesRegex(Track17Error, 'HTTP 502'):
                client.register([{'number': 'RR123456789CN'}])

    def test_batch_is_limited_to_forty_numbers(self):
        with self.assertRaises(ValueError):
            Track17Client(TOKEN).register([{'number': f'RR{index:09d}CN'} for index in range(41)])

    @mute_logger('odoo.addons.qing_delivery_17track.services.client')
    def test_parameter_list_falls_back_and_is_cached(self):
        csv_text = (
            'Carrier Code(运输商代码),Carrier Name(运输商名称),Parameter(参数信息),Require(是否必填)\n'
            '14041,PostNL,destination_country,Yes\n14041,PostNL,postal_code,No\n'
        )
        cache = {'loaded_at': 0.0, 'retry_at': 0.0, 'values': None}
        with patch.dict(track17._parameters_cache, cache, clear=True):
            with patch(f'{CLIENT}.requests.get', side_effect=track17.requests.ConnectionError()) as get:
                self.assertEqual(track17.additional_parameters('190766'), track17.FALLBACK_PARAMETERS['190766'])
                self.assertEqual(track17.additional_parameters('14041'), [])
                self.assertEqual(get.call_count, 1)
            track17._parameters_cache['retry_at'] = 0.0
            response = MagicMock()
            response.content = csv_text.encode('utf-8-sig')
            with patch(f'{CLIENT}.requests.get', return_value=response) as get:
                expected = [{'parameter': 'destination_country', 'required': True},
                            {'parameter': 'postal_code', 'required': False}]
                self.assertEqual(track17.additional_parameters(14041), expected)
                self.assertEqual(track17.additional_parameters('14041'), expected)
                self.assertEqual(get.call_count, 1)
