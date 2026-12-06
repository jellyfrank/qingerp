{
    'name': 'Qing Purchase',
    'summary': 'Buyer-scoped purchases and native vendor bill creation',
    'version': '20.0.1.0.8',
    'category': 'Inventory/Purchase',
    'author': 'Qingdao Ohm Network Technology Co., Ltd.',
    'website': 'https://www.qingsolution.com/',
    'support': 'kevin@odoomommy.com',
    'license': 'LGPL-3',
    'depends': ['qing_base', 'purchase'],
    'data': [
        'security/ir.access.csv',
        'views/view_purchase_order_form.xml',
        'views/view_purchase_order_line_list.xml',
        'views/view_res_partner_form.xml',
    ],
    'assets': {
        'web.assets_backend': ['qing_purchase/static/src/js/purchase_history.js'],
    },
    'application': False,
    'installable': True,
    'description': 'Control purchase access by buyer and create draft vendor bills through native workflows.',
}
