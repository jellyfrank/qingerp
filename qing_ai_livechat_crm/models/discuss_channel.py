"""Turn contact details left with the AI agent into a CRM lead."""

from odoo import models


class DiscussChannel(models.Model):
    _inherit = 'discuss.channel'

    def _qing_ai_livechat_create_lead(self, contact, message_text):
        super()._qing_ai_livechat_create_lead(contact, message_text)
        self.ensure_one()
        channel = self.sudo()
        agent = channel.qing_ai_livechat_agent_id
        team = agent.livechat_crm_team_id
        company = channel.qing_ai_livechat_company_id
        if not team or not company or (team.company_id and team.company_id != company):
            return False
        Lead = self.env['crm.lead'].sudo().with_company(company)
        lead = Lead.search([('origin_channel_id', '=', channel.id), ('type', '=', 'lead')], limit=1)
        if lead:
            return lead
        visitor = channel.channel_member_ids.filtered(lambda member: member.livechat_member_type == 'visitor')[:1]
        name = channel.env._('Website chat: %s', agent.name)
        first = channel.message_ids.filtered(
            lambda message: message.message_type == 'comment' and channel._qing_ai_livechat_from_visitor(message)
        ).sorted('id')[:1]
        if first:
            name = (first.preview or name)[:100]
        values = {
            'company_id': company.id,
            'description': channel._get_channel_history(),
            'email_from': contact.get('email') or False,
            'name': name,
            'origin_channel_id': channel.id,
            'phone': contact.get('phone') or False,
            'source_id': self.env.ref('utm.utm_source_livechat', raise_if_not_found=False).id or False,
            'team_id': team.id or False,
            'type': 'lead',
            'user_id': False,
        }
        if visitor.partner_id and visitor.partner_id.user_ids.filtered(lambda user: not user._is_public()):
            values['partner_id'] = visitor.partner_id.id
        if 'iap_enrich_done' in Lead._fields:
            # The website visitor provided these details for a support follow-up.
            values['iap_enrich_done'] = True
        lead = Lead.create(values)
        lead._assign_userless_lead_in_team(self.env._('livechat discussion'))
        return lead
