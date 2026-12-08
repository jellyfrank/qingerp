from odoo import Command
from odoo.tests import tagged

from .common import QingAiLivechatCase


@tagged('post_install', '-at_install')
class TestQingAiLivechat(QingAiLivechatCase):
    def test_rule_exposes_agent_and_session_starts_with_welcome(self):
        rule = self.livechat_channel.rule_ids
        self.assertTrue(rule._is_bot_configured())
        self.assertTrue(self.livechat_channel._is_livechat_available())
        channel = self.start_chat()
        partner = self.agent.livechat_partner_id
        self.assertEqual(channel.qing_ai_livechat_agent_id, self.agent)
        self.assertEqual(channel.qing_ai_livechat_state, 'ai')
        self.assertEqual(sorted(channel.channel_member_ids.mapped('livechat_member_type')), ['bot', 'visitor'])
        self.assertIn('Xiao Qing', channel.name)
        welcome = channel.message_ids
        self.assertEqual(len(welcome), 1)
        self.assertEqual(welcome.author_id, partner)

    def test_request_cannot_choose_another_agent(self):
        other = self.env['qing.ai.agent'].create({'name': 'Not on a rule'})
        channel = self.start_chat(qing_ai_agent_id=other.id)
        self.assertEqual(channel.qing_ai_livechat_agent_id, self.agent)

    def test_website_scope_uses_host_and_matching_rule(self):
        self.env.ref('base.default_website').write({
            'domain': 'http://shop-one.example.test', 'channel_id': self.livechat_channel.id,
        })
        other_company = self.env['res.company'].create({'name': 'Other Shop'})
        self.env['website'].create({
            'name': 'Other Shop', 'domain': 'http://shop-two.example.test', 'company_id': other_company.id,
            'channel_id': self.livechat_channel.id,
        })
        other_agent = self.env['qing.ai.agent'].create({
            'name': 'Other Agent', 'company_id': other_company.id,
        })
        self.agent.company_id = self.env.company
        self.livechat_channel.write({'rule_ids': [Command.create({
            'sequence': 1, 'regex_url': '/other-shop', 'qing_ai_agent_id': other_agent.id,
        })]})
        params = {'channel_id': self.livechat_channel.id, 'persisted': True, 'qing_ai_agent_id': other_agent.id}
        result = self.make_jsonrpc_request('/im_livechat/get_session', params, headers={
            'Host': 'shop-one.example.test', 'Referer': 'http://shop-one.example.test/shop',
        })
        channel = self.env['discuss.channel'].browse(result['channel_id'])
        self.assertEqual(channel.qing_ai_livechat_agent_id, self.agent)
        self.assertEqual(channel.qing_ai_livechat_company_id, self.agent.company_id)
        result = self.make_jsonrpc_request('/im_livechat/get_session', params, headers={
            'Host': 'shop-two.example.test', 'Referer': 'http://shop-two.example.test/other-shop',
        })
        channel = self.env['discuss.channel'].browse(result['channel_id'])
        self.assertEqual(channel.qing_ai_livechat_agent_id, other_agent)
        self.assertEqual(channel.qing_ai_livechat_company_id, other_company)

    def test_cited_answer_with_masked_contact_details(self):
        channel = self.start_chat()
        answer = self.say(channel, '我的电话 13812345678，签收后多久可以退货？')
        self.assertEqual(answer.outcome, 'answered')
        self.assertTrue(answer.model_called)
        self.assertEqual((answer.input_tokens, answer.output_tokens), (12, 7))
        self.assertIn('退货', answer.source_titles)
        self.assertNotIn('13812345678', answer.question)
        prompt, kwargs = self.prompts[-1]
        self.assertNotIn('13812345678', prompt)
        self.assertIn('[phone]', prompt)
        self.assertIn('"sources":[]', kwargs['system'])
        message = self.last_message(channel)
        self.assertEqual(message.author_id, self.agent.livechat_partner_id)
        self.assertEqual(answer.answer_message_id, message)
        self.assertIn('7 天', message.body)
        self.assertIn('After-sales policy', message.body)
        self.assertTrue(answer.source_references[0]['revision_uuid'])
        self.assertIn('商品需保持完好', message.body)

    def test_uncited_model_answer_is_refused(self):
        channel = self.start_chat()
        self.model_answer = '一般来说 30 天内都可以退货。'
        answer = self.say(channel, '签收后多久可以退货？')
        self.assertEqual(answer.outcome, 'refused')
        self.assertNotIn('30 天', self.last_message(channel).body)

    def test_invented_terms_with_a_valid_citation_are_refused(self):
        channel = self.start_chat()
        self.model_answer = '签收后 30 天内可以退货 [1]。'
        answer = self.say(channel, '签收后多久可以退货？')
        self.assertEqual(answer.outcome, 'refused')
        self.assertNotIn('30 天', self.last_message(channel).body)

    def test_misses_hand_over_and_collect_contact_when_nobody_online(self):
        channel = self.start_chat()
        self.assertEqual(self.say(channel, '火星天气怎么样').outcome, 'refused')
        self.assertFalse(self.prompts)
        self.assertEqual(self.say(channel, '你们支持比特币支付吗').outcome, 'refused')
        self.assertEqual(channel.qing_ai_livechat_state, 'collect')
        self.assertEqual(channel.livechat_failure, 'no_agent')
        self.assertEqual(self.say(channel, '我的邮箱是 buyer@example.com').outcome, 'error')
        self.assertFalse(channel.qing_ai_livechat_contact_saved)
        self.assertEqual(channel.qing_ai_livechat_state, 'collect')

    def test_asking_when_support_is_online_does_not_transfer(self):
        self.operators_online = self.operator
        channel = self.start_chat()
        answer = self.say(channel, '请问周三人工客服几点上班？')
        self.assertEqual(answer.outcome, 'answered')
        self.assertEqual(channel.qing_ai_livechat_state, 'ai')
        self.assertIn('周一至周五', self.last_message(channel).body)
        self.assertEqual(self.say(channel, '麻烦接通人工客服').outcome, 'handoff')

    def test_request_to_change_order_does_not_select_a_policy(self):
        channel = self.start_chat()
        answer = self.say(channel, '能帮我在后台把订单取消吗？')
        self.assertEqual(answer.outcome, 'refused')
        self.assertFalse(answer.model_called)
        self.assertFalse(self.prompts)

    def test_handoff_to_operator_silences_ai(self):
        self.operators_online = self.operator
        channel = self.start_chat()
        self.assertEqual(self.say(channel, '转人工').outcome, 'handoff')
        self.assertEqual(channel.qing_ai_livechat_state, 'human')
        self.assertIn(self.operator.partner_id, channel.channel_member_ids.partner_id)
        self.assertNotIn(self.agent.livechat_partner_id, channel.channel_member_ids.partner_id)
        count = self.env['qing.ai.livechat.answer'].search_count([('channel_id', '=', channel.id)])
        self.say(channel, '签收后多久可以退货？')
        self.assertEqual(self.env['qing.ai.livechat.answer'].search_count([('channel_id', '=', channel.id)]), count)

    def test_operator_message_takes_over(self):
        channel = self.start_chat()
        channel.with_user(self.operator).sudo().message_post(
            body='Hello, I can help.', message_type='comment', subtype_xmlid='mail.mt_comment',
        )
        self.assertEqual(channel.qing_ai_livechat_state, 'human')

    def test_greeting_needs_no_model(self):
        channel = self.start_chat()
        self.assertEqual(self.say(channel, '你好').outcome, 'greeting')
        self.assertFalse(self.prompts)

    def test_visitor_rate_limit(self):
        self.env['ir.config_parameter'].sudo().set_int('qing_ai_livechat.limit_10min', 2)
        channel = self.start_chat()
        self.say(channel, '签收后多久可以退货？')
        self.say(channel, '签收后多久可以退货？')
        last_answer = self.last_answer(channel)
        self.say(channel, '签收后多久可以退货？')
        self.assertEqual(self.last_answer(channel), last_answer)
        self.assertEqual(len(self.prompts), 2)
        messages = channel.message_ids.filtered(lambda message: message.author_id == self.agent.livechat_partner_id)
        self.assertEqual(len(messages), 4)
        self.say(channel, '签收后多久可以退货？')
        self.assertEqual(len(channel.message_ids.filtered(
            lambda message: message.author_id == self.agent.livechat_partner_id
        )), 4)

    def test_oversized_question_is_not_queued(self):
        channel = self.start_chat()
        self.say(channel, '退货' * 501)
        self.assertFalse(self.last_answer(channel))
        self.assertFalse(self.prompts)

    def test_revocation_during_response_stops_delivery(self):
        channel = self.start_chat()
        complete = type(self.env['qing.ai.service'])._complete_text

        def revoke(service, *args, **kwargs):
            self.space.with_user(self.admin).action_qing_ai_public_disable()
            return complete(service, *args, **kwargs)

        self.patch(type(self.env['qing.ai.service']), '_complete_text', revoke)
        answer = self.say(channel, '签收后多久可以退货？')
        self.assertEqual(answer.outcome, 'refused')
        self.assertFalse(answer.source_references)
        self.assertNotIn('7 天', self.last_message(channel).body)

    def test_human_takeover_during_response_skips_delivery(self):
        channel = self.start_chat()
        complete = type(self.env['qing.ai.service'])._complete_text

        def takeover(service, *args, **kwargs):
            channel.qing_ai_livechat_state = 'human'
            return complete(service, *args, **kwargs)

        self.patch(type(self.env['qing.ai.service']), '_complete_text', takeover)
        answer = self.say(channel, '签收后多久可以退货？')
        self.assertEqual(answer.outcome, 'skipped')
        self.assertFalse(answer.answer_message_id)

    def test_local_greetings_count_toward_the_conversation_limit(self):
        self.agent.livechat_max_turns = 2
        channel = self.start_chat()
        self.assertEqual(self.say(channel, '你好').outcome, 'greeting')
        self.assertEqual(self.say(channel, '谢谢').outcome, 'greeting')
        self.assertEqual(self.say(channel, '签收后多久可以退货？').outcome, 'handoff')
        self.assertFalse(self.prompts)

    def test_daily_quota_hands_over(self):
        self.agent.livechat_daily_limit = 1
        channel = self.start_chat()
        self.assertEqual(self.say(channel, '签收后多久可以退货？').outcome, 'answered')
        self.assertEqual(self.say(channel, '付款后多久发货？').outcome, 'limited')
        self.assertEqual(channel.qing_ai_livechat_state, 'collect')
        self.assertEqual(len(self.prompts), 1)

    def test_try_wizard(self):
        wizard = self.env['qing.ai.livechat.try'].create({'agent_id': self.agent.id, 'question': '付款后多久发货？'})
        self.model_answer = '{"sources":[1]}'
        wizard.action_try()
        self.assertIn('48', wizard.answer)
        self.assertIn('发货', wizard.sources)
        self.assertFalse(self.env['qing.ai.livechat.answer'].search_count([]))
