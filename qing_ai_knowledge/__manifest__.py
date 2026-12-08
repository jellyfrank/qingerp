{
    'name': 'Qing AI Knowledge',
    'summary': 'Permission-aware published knowledge retrieval for Qing AI agents',
    'version': '20.0.1.3.1',
    'category': 'Productivity',
    'author': 'Qingdao Ohm Network Technology Co., Ltd.',
    'website': 'https://www.qingsolution.com/',
    'support': 'kevin@odoomommy.com',
    'license': 'LGPL-3',
    'depends': ['qing_ai', 'qing_knowledge'],
    'data': [
        'security/ir.access.csv',
        'views/view_qing_ai_agent.xml',
        'views/view_knowledge_space.xml',
        'views/view_knowledge_article_option.xml',
    ],
    'installable': True,
    'description': 'Let Qing AI retrieve published knowledge articles within the current user’s access rights, '
                   'and answer outside visitors only from spaces an administrator opened for public answers.',
}
