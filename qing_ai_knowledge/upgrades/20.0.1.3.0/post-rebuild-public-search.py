from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    spaces = env['qing.knowledge.space'].search([('qing_ai_public', '=', True)])
    env['qing.ai.knowledge.chunk']._rebuild_for_spaces(spaces)
