from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    channels = env['discuss.channel'].search([
        ('qing_ai_livechat_agent_id', '!=', False), ('qing_ai_livechat_company_id', '=', False),
    ])
    sites_by_channel = env['website'].search([
        ('channel_id', 'in', channels.livechat_channel_id.ids),
    ]).grouped('channel_id')
    for channel in channels:
        sites = sites_by_channel.get(channel.livechat_channel_id, env['website'])
        website = channel.livechat_visitor_id.website_id
        if website not in sites:
            website = sites if len(sites) == 1 else env['website']
        agent = channel.qing_ai_livechat_agent_id
        if website and (not agent.company_id or website.company_id == agent.company_id):
            channel.write({
                'qing_ai_livechat_website_id': website.id,
                'qing_ai_livechat_company_id': website.company_id.id,
            })
        elif not sites:
            channel.qing_ai_livechat_company_id = agent.company_id or env.company
