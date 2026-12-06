from unittest.mock import patch

from odoo import Command
from odoo.tests import TransactionCase, new_test_user

from ..models.delivery_tracking import TOKEN_PARAMETER

MODELS = 'odoo.addons.qing_delivery_17track.models.delivery_tracking'
TOKEN = 'TESTKEY-0123456789'


def track_item(number, status='InTransit', sub_status='InTransit_Departure', carrier=3011, delivered=None):
    """Build one accepted item of gettrackinfo, which is also the data of a webhook."""
    events = [
        {'time_utc': '2026-11-20T08:30:00Z', 'description': 'Departed from sorting center',
         'location': 'Shanghai', 'stage': 'Departure'},
        {'time_utc': '2026-11-19T02:00:00Z', 'description': 'Picked up', 'location': 'Qingdao', 'stage': 'PickedUp'},
    ]
    milestone = [{'key_stage': 'PickedUp', 'time_utc': '2026-11-19T02:00:00Z'}]
    if delivered:
        milestone.append({'key_stage': 'Delivered', 'time_utc': delivered})
        events.insert(0, {'time_utc': delivered, 'description': 'Delivered', 'location': 'Madrid', 'stage': 'Delivered'})
    return {
        'number': number, 'carrier': carrier,
        'track_info': {
            'latest_status': {'status': status, 'sub_status': sub_status},
            'latest_event': events[0],
            'milestone': milestone,
            'tracking': {'providers': [{'provider': {'key': carrier}, 'events': events}]},
        },
    }


def rejected(number, code, message='rejected'):
    return {'number': number, 'error': {'code': code, 'message': message}}


class Track17Common(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['ir.config_parameter'].sudo().set_str(TOKEN_PARAMETER, TOKEN)
        cls.Tracking = cls.env['qing.delivery.tracking']
        cls.china_post = cls.env.ref('qing_delivery_17track.tracking_carrier_3011')
        cls.fedex = cls.env.ref('qing_delivery_17track.tracking_carrier_100003')
        cls.method = cls.env['delivery.carrier'].create({
            'name': 'Tracked forwarder',
            'product_id': cls.env.ref('delivery.product_product_delivery').id,
            'track17_enabled': True,
            'track17_carrier_id': cls.china_post.id,
        })
        cls.partner = cls.env['res.partner'].create({
            'name': 'Tracked recipient', 'phone': '+34 600 11 22 33', 'zip': '28001',
            'country_id': cls.env.ref('base.es').id,
        })
        cls.manager = new_test_user(
            cls.env, login='track17_manager', groups='stock.group_stock_manager',
            company_id=cls.env.company.id, company_ids=[Command.set(cls.env.company.ids)],
        )

    def setUp(self):
        super().setUp()
        # Never download the public parameter list or touch the scheduler from a test.
        self.parameters = self.startPatcher(patch(f'{MODELS}.track17.additional_parameters', return_value=[]))
        self.startPatcher(patch.object(type(self.env['ir.cron']), '_trigger'))
        self.register = self.startPatcher(patch(f'{MODELS}.Track17Client.register', side_effect=self._accept_all))
        self.info = self.startPatcher(patch(f'{MODELS}.Track17Client.get_track_info', return_value=([], [])))
        self.delete = self.startPatcher(patch(f'{MODELS}.Track17Client.delete', return_value=([], [])))

    @staticmethod
    def _accept_all(items):
        return [{'number': item['number'], 'carrier': item.get('carrier')} for item in items], []

    def _picking(self, tracking_ref, carrier=None, partner=None):
        picking_type = self.env['stock.picking.type'].search(
            [('code', '=', 'outgoing'), ('company_id', '=', self.env.company.id)], limit=1)
        return self.env['stock.picking'].create({
            'picking_type_id': picking_type.id,
            'location_id': picking_type.default_location_src_id.id,
            'location_dest_id': self.env.ref('stock.stock_location_customers').id,
            'partner_id': (partner or self.partner).id,
            'carrier_id': (carrier or self.method).id,
            'carrier_tracking_ref': tracking_ref,
        })
