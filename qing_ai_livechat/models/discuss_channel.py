"""Website live chats answered by a Qing AI agent until a person takes over."""

import logging

from markupsafe import Markup

from odoo import api, fields, models
from odoo.tools import SQL

_logger = logging.getLogger(__name__)

LIVECHAT_STATES = [
    ('ai', 'AI Answering'),
    ('collect', 'Waiting for Contact Details'),
    ('human', 'Human Operator'),
]


class DiscussChannel(models.Model):
    _inherit = 'discuss.channel'

    qing_ai_livechat_agent_id = fields.Many2one(
        'qing.ai.agent', string='AI Agent', readonly=True, index='btree_not_null', ondelete='set null',
    )
    qing_ai_livechat_company_id = fields.Many2one('res.company', readonly=True, index=True)
    qing_ai_livechat_website_id = fields.Many2one('website', readonly=True, ondelete='set null')
    qing_ai_livechat_contact_saved = fields.Boolean(string='Contact Details Received', readonly=True)
    qing_ai_livechat_misses = fields.Integer(string='Unanswered in a Row', readonly=True)
    qing_ai_livechat_state = fields.Selection(LIVECHAT_STATES, string='AI Live Chat Status', readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        channels = super().create(vals_list)
        for channel in channels.filtered('qing_ai_livechat_agent_id'):
            channel._qing_ai_livechat_welcome()
        return channels

    def _add_members(self, **kwargs):
        members = super()._add_members(**kwargs)
        agents = members.filtered(lambda member: member.livechat_member_type == 'agent')
        for channel in agents.channel_id.sudo():
            if channel.qing_ai_livechat_agent_id and channel.qing_ai_livechat_state != 'human':
                channel.qing_ai_livechat_state = 'human'
        return members

    def _message_post_after_hook(self, message):
        result = super()._message_post_after_hook(message)
        if self.env.context.get('qing_ai_livechat_reply'):
            return result
        for channel in self.sudo().filtered(lambda item: item.channel_type == 'livechat' and item.qing_ai_livechat_agent_id):
            channel._qing_ai_livechat_on_message(message)
        return result

    def _qing_ai_livechat_can_reply(self, *, lock=False):
        if not self.exists():
            return False
        if lock:
            self.flush_recordset(['qing_ai_livechat_state', 'livechat_end_dt'])
            self.env.cr.execute(SQL('SELECT id FROM discuss_channel WHERE id = %s FOR UPDATE', self.id))
            if not self.env.cr.fetchone():
                return False
            self.invalidate_recordset([
                'qing_ai_livechat_state', 'livechat_end_dt', 'qing_ai_livechat_agent_id',
                'qing_ai_livechat_contact_saved', 'qing_ai_livechat_misses',
            ])
        agent = self.qing_ai_livechat_agent_id
        company = self.qing_ai_livechat_company_id
        website = self.qing_ai_livechat_website_id
        if lock and agent:
            self.env.cr.execute(SQL('SELECT id FROM qing_ai_agent WHERE id = %s FOR SHARE', agent.id))
            agent.invalidate_recordset(['active', 'company_id', 'knowledge_space_ids'])
        return (
            not self.livechat_end_dt and self.qing_ai_livechat_state in ('ai', 'collect')
            and company and agent.active and (not agent.company_id or agent.company_id == company)
            and (not website or (
                website.company_id == company and website.channel_id == self.livechat_channel_id
            ))
        )

    def _qing_ai_livechat_on_message(self, message):
        """Queue an answer to a visitor message; a staff message silences the agent."""
        self.ensure_one()
        if message.message_type != 'comment' or self.qing_ai_livechat_state not in ('ai', 'collect'):
            return
        if message.author_id and message.author_id == self.qing_ai_livechat_agent_id.livechat_partner_id:
            return
        if self._qing_ai_livechat_from_visitor(message):
            self.env['qing.ai.livechat.answer']._enqueue(self, message)
        elif message.author_id.user_ids.filtered(lambda user: user._is_internal()):
            self.qing_ai_livechat_state = 'human'

    def _qing_ai_livechat_from_visitor(self, message):
        visitors = self.channel_member_ids.filtered(lambda member: member.livechat_member_type == 'visitor')
        if message.author_guest_id:
            return message.author_guest_id in visitors.guest_id
        return bool(message.author_id) and message.author_id in visitors.partner_id

    def _qing_ai_livechat_lang(self):
        """The channel in the visitor's language, for texts the agent writes."""
        self.ensure_one()
        channel = self.sudo()
        visitor = channel.channel_member_ids.filtered(lambda member: member.livechat_member_type == 'visitor')[:1]
        lang = (channel.livechat_lang_id.code or visitor.guest_id.lang or visitor.partner_id.lang
                or self.env.lang)
        return channel.with_context(lang=lang)

    def _qing_ai_livechat_post(self, body):
        """Post ``body`` as the AI agent without making it a follower."""
        self.ensure_one()
        partner = self.qing_ai_livechat_agent_id._qing_ai_livechat_partner()
        return self.with_context(mail_post_autofollow_author_skip=True, qing_ai_livechat_reply=True).sudo().message_post(
            author_id=partner.id, body=body, message_type='comment', subtype_xmlid='mail.mt_comment',
        )

    def _qing_ai_livechat_typing(self, is_typing):
        """Show or hide the agent's typing indicator; cosmetic, so never fail the caller."""
        self.ensure_one()
        partner = self.qing_ai_livechat_agent_id.sudo().livechat_partner_id
        members = self.sudo().channel_member_ids.filtered(lambda member: partner and member.partner_id == partner)
        try:
            members._notify_typing(is_typing)
        except Exception:  # noqa: BLE001 - the answer itself must not depend on the indicator
            _logger.debug('Qing AI live chat typing indicator failed for channel %s', self.id, exc_info=True)

    def _qing_ai_livechat_welcome(self):
        channel = self._qing_ai_livechat_lang()
        agent = channel.qing_ai_livechat_agent_id.with_env(channel.env)
        welcome = agent.livechat_welcome or channel.env._('Hello! How can I help you?')
        notice = channel.env._('Answers are generated by AI from our published help articles and may be incomplete.')
        channel._qing_ai_livechat_post(
            Markup('<p>%s</p><p class="text-muted small">%s</p>') % (welcome, notice)
        )

    def _qing_ai_livechat_visitor_name(self):
        self.ensure_one()
        visitor = self.sudo().channel_member_ids.filtered(lambda member: member.livechat_member_type == 'visitor')[:1]
        return visitor.partner_id.name or visitor.guest_id.name or ''

    def _qing_ai_livechat_forward(self):
        """
        Hand the chat to an available human operator.

        When nobody is online the agent keeps the chat and asks for contact details instead.

        :return: the operator, or False when nobody is available
        """
        self.ensure_one()
        channel = self._qing_ai_livechat_lang()
        operator = False
        if channel.livechat_channel_id:
            operator = channel._get_human_operator(None, self.env['chatbot.script.step'])
        if operator:
            operator_name = operator.livechat_username or operator.name
            channel._qing_ai_livechat_post(
                Markup('<p>%s</p>') % channel.env._('Transferring you to %s. Please wait a moment.', operator_name)
            )
            bot_member = channel.channel_member_ids.filtered(
                lambda member: member.partner_id == channel.qing_ai_livechat_agent_id.livechat_partner_id
            )
            channel._add_members(
                create_member_params={'livechat_member_type': 'agent'},
                inviting_partner=bot_member.partner_id,
                users=operator,
                skip_chatbot_current_step_reset=True,
            )
            bot_member.exists().unlink()
            channel.write({
                'livechat_failure': 'no_answer',
                'name': ' '.join(filter(None, [channel._qing_ai_livechat_visitor_name(), operator_name])),
                'qing_ai_livechat_state': 'human',
            })
            channel._broadcast(operator)
            return operator
        channel.write({'livechat_failure': 'no_agent', 'qing_ai_livechat_state': 'collect'})
        if channel.qing_ai_livechat_contact_saved:
            text = channel.env._('No colleague is online right now. We already have your contact details '
                                 'and will get back to you soon.')
        else:
            text = channel.env._('No colleague is online right now. Please leave your email or phone number '
                                 'and we will contact you as soon as possible.')
        channel._qing_ai_livechat_post(Markup('<p>%s</p>') % text)
        return False

    def _qing_ai_livechat_contact_received(self, contact, message_text):
        """
        Thank the visitor for contact details left while no operator was online.

        :param contact: dict with ``email`` and ``phone`` found in the visitor message
        :param message_text: plain text of that message
        """
        self.ensure_one()
        channel = self._qing_ai_livechat_lang()
        try:
            with self.env.cr.savepoint():
                lead = channel._qing_ai_livechat_create_lead(contact, message_text)
        except Exception:  # noqa: BLE001 - keep the visitor message and report a follow-up failure
            _logger.exception('Could not record follow-up for live chat %s', self.id)
            lead = False
        if not lead:
            channel._qing_ai_livechat_post(Markup('<p>%s</p>') % channel.env._(
                'We could not register your contact details for follow-up. '
                'Please try again later or contact us through another channel.'
            ))
            return False
        channel.write({'qing_ai_livechat_contact_saved': True, 'qing_ai_livechat_state': 'ai'})
        channel._qing_ai_livechat_post(Markup('<p>%s</p>') % channel.env._(
            'Thank you! We have received your contact details and a colleague will get back to you soon. '
            'You can keep asking me questions in the meantime.'
        ))
        return True

    def _qing_ai_livechat_create_lead(self, contact, message_text):
        """Hook for CRM: record a follow-up for the contact details the visitor left."""
        return False
