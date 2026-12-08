"""Let administrators see how the AI agent would answer before visitors do."""

from markupsafe import Markup

from odoo import fields, models
from odoo.exceptions import UserError


class QingAiLivechatTry(models.TransientModel):
    _name = 'qing.ai.livechat.try'
    _description = 'Try Qing AI Live Chat Answers'

    agent_id = fields.Many2one('qing.ai.agent', string='AI Agent', required=True, domain=[('active', '=', True)])
    answer = fields.Html(readonly=True, sanitize=True)
    outcome = fields.Char(readonly=True)
    public_space_names = fields.Char(string='Public Spaces', compute='_compute_public_space_names')
    question = fields.Text(required=True)
    sources = fields.Text(readonly=True)

    def _compute_public_space_names(self):
        for wizard in self:
            spaces = wizard.agent_id._qing_ai_livechat_spaces() if wizard.agent_id else False
            wizard.public_space_names = ', '.join(spaces.mapped('name')) if spaces else self.env._('None')

    def action_try(self):
        self.ensure_one()
        question = (self.question or '').strip()
        if not question:
            raise UserError(self.env._('Enter a question.'))
        agent = self.agent_id
        if not agent.active or (agent.company_id and agent.company_id not in self.env.companies):
            raise UserError(self.env._('Select an active AI agent for your current companies.'))
        company = agent.company_id or self.env.company
        composer = self.env['qing.ai.livechat.answer'].with_company(company)
        result = composer._compose(agent.sudo().with_company(company), question[:1000])
        labels = {
            'answered': self.env._('Answered from public sources'),
            'refused': self.env._('No matching public source; the visitor gets a polite refusal'),
        }
        self.write({
            'answer': Markup(result['body']),
            'outcome': labels[result['outcome']],
            'sources': '\n'.join(result['sources']),
        })
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
            'view_mode': 'form', 'target': 'new', 'name': self.env._('Try AI Answers'),
        }
