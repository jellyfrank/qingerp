"""Let a live chat rule hand new website chats to a Qing AI agent."""

from urllib.parse import urlsplit

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.http import request


class ImLivechatChannel(models.Model):
    _inherit = 'im_livechat.channel'

    def _get_operator_info(self, /, *, lang, country_id, previous_operator_id=None, chatbot_script_id=None, **kwargs):
        rule, website = self._qing_ai_livechat_rule(country_id)
        agent = rule.qing_ai_agent_id
        company = website.company_id or self.env.company
        if (not chatbot_script_id and agent.active
                and (not agent.company_id or agent.company_id == company)):
            return {
                'agent': self.env['res.users'],
                'chatbot_script': self.env['chatbot.script'],
                'operator_partner': agent._qing_ai_livechat_partner(),
                'operator_model': 'qing.ai.agent',
                'qing_ai_agent': agent,
                'qing_ai_company': company,
                'qing_ai_website': website,
            }
        return super()._get_operator_info(lang=lang, country_id=country_id, previous_operator_id=previous_operator_id,
                                          chatbot_script_id=chatbot_script_id, **kwargs)

    def _qing_ai_livechat_rule(self, country_id):
        """Use the website selected by native host routing and the native matched rule."""
        rules = self.env['im_livechat.channel.rule'].sudo()
        Website = self.env['website'].sudo()
        if not request:
            return rules, Website
        host = request.httprequest.host
        website = Website.browse(self.env['ir.http']._get_host_id_from_domain(host)).exists()
        url = request.httprequest.referrer or ''
        assigned = Website.search([('channel_id', '=', self.id)])
        if assigned and website not in assigned:
            return rules, website
        # The native standalone support page is available for unassigned channels.
        if not assigned:
            website = Website
        if url and urlsplit(url).netloc != host:
            return rules, website
        rule = rules.match_rule(self.id, url, country_id)
        return rule.filtered(lambda item: item.action != 'hide_button'), website

    def _get_livechat_discuss_channel_vals(self, /, *, chatbot_script=None, agent=None, operator_partner, operator_model, **kwargs):
        values = super()._get_livechat_discuss_channel_vals(
            chatbot_script=chatbot_script, agent=agent, operator_partner=operator_partner,
            operator_model=operator_model, **kwargs,
        )
        if operator_model == 'qing.ai.agent' and kwargs.get('qing_ai_agent'):
            values.update({
                'qing_ai_livechat_agent_id': kwargs['qing_ai_agent'].id,
                'qing_ai_livechat_company_id': kwargs['qing_ai_company'].id,
                'qing_ai_livechat_website_id': kwargs['qing_ai_website'].id,
                'qing_ai_livechat_state': 'ai',
            })
        return values

    def _get_channel_name(self, /, *, visitor_user=None, guest=None, agent, chatbot_script, operator_model, **kwargs):
        if operator_model == 'qing.ai.agent' and kwargs.get('qing_ai_agent'):
            visitor = visitor_user.display_name if visitor_user else (guest.name if guest else '')
            return ' '.join(filter(None, [visitor, kwargs['qing_ai_agent'].name]))
        return super()._get_channel_name(visitor_user=visitor_user, guest=guest, agent=agent,
                                         chatbot_script=chatbot_script, operator_model=operator_model, **kwargs)

    def _is_livechat_available(self):
        return super()._is_livechat_available() or bool(self.sudo().rule_ids.qing_ai_agent_id.filtered('active'))


class ImLivechatChannelRule(models.Model):
    _inherit = 'im_livechat.channel.rule'

    qing_ai_agent_id = fields.Many2one(
        'qing.ai.agent', string='AI Agent', index='btree_not_null', ondelete='set null',
        domain=[('active', '=', True)],
        help='Answer visitors with this AI agent from its knowledge spaces opened for public answers.',
    )

    @api.constrains('qing_ai_agent_id', 'chatbot_script_id')
    def _check_qing_ai_agent_or_chatbot(self):
        if self.filtered(lambda rule: rule.qing_ai_agent_id and rule.chatbot_script_id):
            raise ValidationError(self.env._('A rule can use either a chatbot or an AI agent, not both.'))

    def _is_bot_configured(self):
        return super()._is_bot_configured() or bool(self.qing_ai_agent_id.active)

    def _store_channel_rule_fields(self, res):
        super()._store_channel_rule_fields(res)
        res.attr('qing_ai_agent_id', lambda rule: rule.sudo().qing_ai_agent_id.filtered('active').id or False)
