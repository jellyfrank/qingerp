import hashlib
import json
from unittest.mock import patch

from odoo.tests import HttpCase, tagged

from ..models.delivery_tracking import TOKEN_PARAMETER
from .common import MODELS, TOKEN, track_item

URL = '/qing_delivery_17track/webhook'


@tagged('post_install', '-at_install')
class TestTrack17Webhook(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_str(TOKEN_PARAMETER, TOKEN)

    def setUp(self):
        super().setUp()
        self.startPatcher(patch(f'{MODELS}.track17.additional_parameters', return_value=[]))
        self.startPatcher(patch.object(type(self.env['ir.cron']), '_trigger'))
        self.tracking = self.env['qing.delivery.tracking'].create({'name': 'QINGTEST0001CN'})

    def _push(self, payload, sign=None, key=TOKEN):
        raw = json.dumps(payload).encode()
        if sign is None:
            sign = hashlib.sha256(raw + b'/' + key.encode()).hexdigest()
        return self.url_open(URL, data=raw, headers={'Content-Type': 'application/json', 'sign': sign})

    def test_only_signed_notifications_are_applied(self):
        payload = {'event': 'TRACKING_UPDATED', 'data': track_item('QINGTEST0001CN', 'Delivered', 'Delivered_Other',
                                                                   delivered='2026-11-25T10:00:00Z')}
        self.assertEqual(self._push(payload, sign='0' * 64).status_code, 403)
        self.assertEqual(self._push(payload, key='another-key').status_code, 403)
        self.assertEqual(self._push(payload, sign='').status_code, 403)
        self.assertEqual(self.tracking.state, 'pending')

        response = self._push(payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, 'ok')
        self.tracking.invalidate_recordset()
        self.assertEqual(self.tracking.state, 'delivered')
        self.assertTrue(self.tracking.delivered_date)

        self.assertEqual(self._push({'event': 'TRACKING_UPDATED'}).status_code, 400)
        self.assertEqual(self._push({'event': 'TRACKING_UPDATED', 'data': {'number': 'UNKNOWN0000CN'}}).status_code, 200)

    def test_missing_key_refuses_notifications(self):
        self.env['ir.config_parameter'].sudo().set_str(TOKEN_PARAMETER, '')
        payload = {'event': 'TRACKING_UPDATED', 'data': track_item('QINGTEST0001CN')}
        self.assertEqual(self._push(payload).status_code, 503)
        self.assertEqual(self.url_open(URL).status_code, 405)
