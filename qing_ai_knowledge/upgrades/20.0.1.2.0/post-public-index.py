from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    chunks = env['qing.ai.knowledge.chunk']
    chunks.search([]).unlink()
    spaces = env['qing.knowledge.space'].search([('qing_ai_public', '=', True)])
    chunks._rebuild_for_spaces(spaces)
