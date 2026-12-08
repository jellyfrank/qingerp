{
    'name': 'Qing AI Website Live Chat',
    'summary': 'AI answers for website live chat visitors, grounded in public knowledge spaces',
    'version': '20.0.1.2.0',
    'category': 'Website/Live Chat',
    'author': 'Qingdao Ohm Network Technology Co., Ltd.',
    'website': 'https://www.qingsolution.com/',
    'support': 'kevin@odoomommy.com',
    'license': 'LGPL-3',
    'depends': ['qing_ai_knowledge', 'website_livechat'],
    'data': [
        'security/ir.access.csv',
        'data/ir_cron.xml',
        'views/view_qing_ai_agent.xml',
        'views/view_im_livechat_channel_rule.xml',
        'views/view_qing_ai_livechat_answer.xml',
        'wizard/view_qing_ai_livechat_try.xml',
        'views/menus.xml',
    ],
    'assets': {
        'im_livechat.assets_embed_core': [
            'qing_ai_livechat/static/src/core/common/**/*',
            'qing_ai_livechat/static/src/embed/common/**/*',
        ],
        'web.assets_backend': [
            'qing_ai_livechat/static/src/core/common/**/*',
        ],
    },
    'installable': True,
    'description': 'Let a Qing AI agent answer website live chat visitors only from knowledge spaces opened '
                   'for public answers, cite its sources, hand over to a human operator, and collect contact '
                   'details when nobody is online.',
}
