from odoo import fields, models


class QingAiAgent(models.Model):
    _inherit = 'qing.ai.agent'

    livechat_crm_team_id = fields.Many2one(
        'crm.team', string='Lead Sales Team',
        help='Sales team of leads created from contact details visitors leave with this agent.',
    )
