"""Live chat settings of an AI agent."""

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class QingAiAgent(models.Model):
    _inherit = 'qing.ai.agent'

    livechat_daily_limit = fields.Integer(
        string='Daily Answer Limit', default=500,
        help='Model calls this agent may make for website visitors per day. 0 means no limit.',
    )
    livechat_max_turns = fields.Integer(
        string='Answers per Chat', default=30,
        help='After this many answers in one chat, the visitor is handed over to a human operator.',
    )
    livechat_monthly_limit = fields.Integer(
        string='Monthly Answer Limit', default=10000,
        help='Model calls this agent may make for website visitors per month. 0 means no limit.',
    )
    livechat_partner_id = fields.Many2one(
        'res.partner', string='Live Chat Identity', readonly=True, copy=False,
        help='Hidden contact shown to visitors as the author of AI answers.',
    )
    livechat_quota_notice = fields.Char(readonly=True, copy=False)
    livechat_welcome = fields.Text(
        string='Welcome Message', translate=True,
        default=lambda self: self.env._(
            'Hello! I am the AI assistant. Ask me about our products and services. '
            'Reply "human" at any time to talk to a colleague.'
        ),
    )

    @api.constrains('livechat_daily_limit', 'livechat_monthly_limit', 'livechat_max_turns')
    def _check_livechat_limits(self):
        for agent in self:
            if min(agent.livechat_daily_limit, agent.livechat_monthly_limit, agent.livechat_max_turns) < 0:
                raise ValidationError(self.env._('Live chat limits cannot be negative.'))

    def _qing_ai_livechat_partner(self):
        """Return the hidden contact that posts this agent's live chat answers."""
        self.ensure_one()
        agent = self.sudo()
        if not agent.livechat_partner_id:
            agent.livechat_partner_id = self.env['res.partner'].sudo().with_context(active_test=False).create({
                'active': False, 'image_1920': agent.image_1920, 'name': agent.name,
            })
        return agent.livechat_partner_id

    def _qing_ai_livechat_spaces(self):
        """Knowledge spaces of this agent that are open for public answers."""
        self.ensure_one()
        return self.sudo().knowledge_space_ids.filtered(
            lambda space: space.active and space.qing_ai_public and space.company_id == self.env.company
        )

    def write(self, values):
        result = super().write(values)
        if {'name', 'image_1920'} & values.keys():
            for agent in self.sudo().filtered('livechat_partner_id'):
                agent.livechat_partner_id.write({'name': agent.name, 'image_1920': agent.image_1920})
        return result

    def action_qing_ai_livechat_try(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Try AI Answers'),
            'res_model': 'qing.ai.livechat.try',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_agent_id': self.id},
        }
