from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    Lead = env['crm.lead'].with_context(active_test=False)
    if 'iap_enrich_done' in Lead._fields:
        Lead.search([
            ('origin_channel_id.qing_ai_livechat_agent_id', '!=', False),
            ('iap_enrich_done', '=', False),
        ]).write({'iap_enrich_done': True})
