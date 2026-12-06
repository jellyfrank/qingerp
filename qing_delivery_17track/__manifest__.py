{
    'name': 'Shipment Tracking (17TRACK)',
    'summary': 'Track any carrier tracking number through 17TRACK: status, route, delivery date and alerts',
    'description': """
Universal shipment tracking for QingERP, powered by the 17TRACK tracking API.

- Works with any delivery method: turn on 17TRACK tracking and optionally pick the carrier.
- Tracking numbers on transfers are registered and followed automatically.
- Track a number that has no transfer from the Shipment Tracking menu.
- Status, latest event, pickup and delivery dates and the full route are stored.
- Webhook updates verified with the 17TRACK signature; scheduled refresh as a fallback.
- Carriers needing a postal code, phone number or country get them from the recipient.
- Synchronization failures are listed and sent once to a notification group.

Requires a 17TRACK API account. Registering a tracking number consumes 17TRACK quota.
""",
    'version': '20.0.1.0.0',
    'category': 'Inventory/Delivery',
    'author': 'Qingdao Ohm Network Technology Co., Ltd.',
    'website': 'https://www.qingsolution.com/',
    'support': 'kevin@odoomommy.com',
    'license': 'LGPL-3',
    'depends': ['qing_delivery', 'mail'],
    'excludes': ['mommy_delivery_17track'],
    'external_dependencies': {'python': ['requests']},
    'data': [
        'security/ir.access.csv',
        'data/qing.delivery.tracking.carrier.csv',
        'data/ir_cron.xml',
        'views/view_delivery_tracking_carrier.xml',
        'views/view_delivery_tracking.xml',
        'views/view_delivery_carrier_form.xml',
        'views/view_stock_picking_form.xml',
        'wizard/view_res_config_settings_form.xml',
    ],
    'images': ['static/description/icon.png'],
    'installable': True,
    'application': False,
}
