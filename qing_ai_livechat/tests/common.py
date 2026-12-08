from uuid import uuid4

from odoo import Command
from odoo.tests import HttpCase, new_test_user

POLICY = """# 售后政策

## 退货
签收后 7 天内可申请无理由退货，商品需保持完好。

## 发货
付款后 48 小时内从青岛仓库发货。

## 人工客服在线时间
人工客服周一至周五 9:00–18:00 在线。
"""


class QingAiLivechatCase(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(cls.env, login='qing-ai-livechat-admin', groups='base.group_user,base.group_system')
        cls.operator = new_test_user(cls.env, login='qing-ai-livechat-operator', name='Operator Olga',
                                     groups='base.group_user,im_livechat.im_livechat_group_user')
        space = cls.env['qing.knowledge.space'].with_user(cls.admin).create({'name': 'Help Center'})
        info = space.with_user(cls.admin).create_article('After-sales policy')
        draft = cls.env['qing.knowledge.draft'].sudo().search([('uuid', '=', info['draft_uuid'])])
        saved = draft.with_user(cls.admin).save_draft(info['draft_version'], 'After-sales policy', '', POLICY)
        submitted = draft.with_user(cls.admin).submit_draft(saved['draft_version'])
        draft.with_user(cls.admin).publish_draft(submitted['draft_version'], False, submitted['content_hash'],
                                                 str(uuid4()))
        space.with_user(cls.admin).action_qing_ai_public_enable()
        cls.space = space
        cls.agent = cls.env['qing.ai.agent'].create({
            'name': 'Xiao Qing', 'knowledge_space_ids': [Command.link(space.id)],
        })
        cls.livechat_channel = cls.env['im_livechat.channel'].create({
            'name': 'Website', 'user_ids': [Command.link(cls.operator.id)],
            'rule_ids': [Command.create({'qing_ai_agent_id': cls.agent.id})],
        })

    def setUp(self):
        super().setUp()
        self.operators_online = self.env['res.users']
        self.prompts = []
        test = self

        def _compute_available_operator_ids(channel_self):
            for record in channel_self:
                record.available_operator_ids = test.operators_online

        def _complete_text(service_self, prompt, **kwargs):
            test.prompts.append((prompt, kwargs))
            return {'text': test.model_answer, 'model': 'mock-model',
                    'usage': {'input_tokens': 12, 'output_tokens': 7}, 'truncated': False}

        # Answers already in the database (e.g. from a manual trial) must not count against limits.
        self.env['qing.ai.livechat.answer'].sudo().search([]).unlink()
        self.model_answer = '{"sources": [1]}'
        self.patch(type(self.env['im_livechat.channel']), '_compute_available_operator_ids',
                   _compute_available_operator_ids)
        self.patch(type(self.env['qing.ai.service']), '_complete_text', _complete_text)
        self.patch(type(self.env['qing.ai.guide']), '_online_allowed', lambda guide_self: True)

    def start_chat(self, **params):
        data = self.make_jsonrpc_request('/im_livechat/get_session', dict({
            'channel_id': self.livechat_channel.id, 'persisted': True,
        }, **params))
        return self.env['discuss.channel'].browse(data['channel_id']) if data else False

    def say(self, channel, body):
        self.make_jsonrpc_request('/mail/message/post', {
            'thread_model': 'discuss.channel', 'thread_id': channel.id,
            'post_data': {'body': body, 'message_type': 'comment', 'subtype_xmlid': 'mail.mt_comment'},
        })
        self.env['qing.ai.livechat.answer']._process_pending()
        return self.last_answer(channel)

    def last_answer(self, channel):
        return self.env['qing.ai.livechat.answer'].search([('channel_id', '=', channel.id)], limit=1)

    def last_message(self, channel):
        return channel.message_ids.sorted('id')[-1]
