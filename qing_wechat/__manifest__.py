{
    'name': 'WeChat Official Account / 微信公众号',
    'summary': '公众号接入、粉丝、消息、自动回复、菜单与微信登录 / Official Account connector',
    'description': '''
        Connect a WeChat Official Account (service or subscription account) with QingERP.

        * Callback server configuration in plain or safe (encrypted) mode
        * Followers synchronized and linked to contacts
        * Received and sent messages kept as history; text replies within 48 hours
        * Automatic replies for new followers, keywords, menu clicks and other messages
        * Custom menu management and publishing
        * Password-free sign-in from the WeChat browser for users who bound their account

        Business template messages, customer service sessions, follower tags,
        broadcasts and several accounts per company are in the commercial edition.
    ''',
    'author': 'Qingdao Ohm Network Technology Co., Ltd.',
    'website': 'https://www.qingsolution.com/',
    'support': 'kevin@odoomommy.com',
    'category': 'Marketing',
    'version': '20.0.1.1.1',
    'license': 'LGPL-3',
    'depends': ['qing_base', 'mail', 'website'],
    # The Solutions module manages the same Official Account callbacks.
    'excludes': ['mommy_wechat'],
    'external_dependencies': {'python': ['odoo-wechatpy']},
    'data': [
        'security/security.xml',
        'security/ir.access.csv',
        'views/view_qing_wechat_account_form.xml',
        'views/view_qing_wechat_account_list.xml',
        'views/view_qing_wechat_follower_form.xml',
        'views/view_qing_wechat_follower_list.xml',
        'views/view_qing_wechat_message_form.xml',
        'views/view_qing_wechat_message_list.xml',
        'views/view_qing_wechat_reply_rule_form.xml',
        'views/view_qing_wechat_reply_rule_list.xml',
        'views/view_qing_wechat_menu_form.xml',
        'views/view_qing_wechat_menu_list.xml',
        'views/templates.xml',
        'views/portal_wechat_templates.xml',
        'data/ir_cron.xml',
        'views/view_qing_wechat_message_form_extension.xml',
        'wizard/view_qing_wechat_compose_form.xml',
        'views/actions_menus.xml',
        'views/view_ir_actions_server_form.xml',
        'views/view_wechat_conversation_kanban.xml',
        'views/view_qing_wechat_template.xml',
        'views/view_res_partner_form.xml',
        'views/view_qing_wechat_binding.xml',
        'views/view_qing_wechat_scenario.xml',
        'wizard/view_qing_wechat_invite_form.xml',
    ],
    'images': ['static/description/icon.png'],
    'assets': {'web.assets_backend': ['qing_wechat/static/src/js/discuss.js']},
    'application': True,
    'installable': True,
}
