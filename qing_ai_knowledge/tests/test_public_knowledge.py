from uuid import uuid4

from odoo.exceptions import AccessError
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.qing_ai_knowledge.models.knowledge_chunk import split_markdown

POLICY = """# 售后政策

## 退货
签收后 7 天内可申请无理由退货，商品需保持完好。

## 发货
付款后 48 小时内从青岛仓库发货。
"""


@tagged('post_install', '-at_install')
class TestPublicKnowledge(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.admin = new_test_user(cls.env, login='qing-ai-public-admin', groups='base.group_user,base.group_system')
        cls.other_admin = new_test_user(cls.env, login='qing-ai-public-admin2',
                                        groups='base.group_user,base.group_system')
        cls.reader = new_test_user(cls.env, login='qing-ai-public-reader', groups='base.group_user')
        cls.space = cls.env['qing.knowledge.space'].with_user(cls.admin).create({'name': 'Help Center'})
        cls.space.with_user(cls.admin).set_member(cls.reader.id, 'reader')
        cls.article = cls._publish('After-sales policy', POLICY)
        cls.Chunk = cls.env['qing.ai.knowledge.chunk']

    @classmethod
    def _publish(cls, title, markdown, article=None):
        if article:
            info = article.with_user(cls.admin).open_draft()
        else:
            info = cls.space.with_user(cls.admin).create_article(title)
        draft = cls.env['qing.knowledge.draft'].sudo().search([('uuid', '=', info['draft_uuid'])])
        current = article.sudo().published_revision_id.uuid if article else False
        saved = draft.with_user(cls.admin).save_draft(info['draft_version'], title, '', markdown)
        submitted = draft.with_user(cls.admin).submit_draft(saved['draft_version'])
        draft.with_user(cls.admin).publish_draft(submitted['draft_version'], current,
                                                 submitted['content_hash'], str(uuid4()))
        return article or cls.env['qing.knowledge.article'].sudo().search([('uuid', '=', info['article_uuid'])])

    def test_split_keeps_sections(self):
        chunks = split_markdown(POLICY)
        self.assertEqual([heading for heading, _text in chunks], ['售后政策 / 退货', '售后政策 / 发货'])
        long_chunks = split_markdown('# A\n\n' + '很长的句子。' * 400, limit=200)
        self.assertTrue(all(len(text) <= 200 for _heading, text in long_chunks))

    def test_only_opened_spaces_answer(self):
        question = '签收后多久可以退货？'
        self.assertEqual(self.Chunk._search_public(self.space, question), [])
        with self.assertRaises(AccessError):
            self.space.with_user(self.reader).action_qing_ai_public_enable()
        with self.assertRaises(AccessError):
            self.space.with_user(self.other_admin).action_qing_ai_public_enable()
        self.space.with_user(self.admin).action_qing_ai_public_enable()
        event = self.env['qing.knowledge.event'].sudo().search([('space_id', '=', self.space.id)], order='id desc',
                                                                limit=1)
        self.assertEqual(event.kind, 'ai_public_on')
        passages = self.Chunk._search_public(self.space, question)
        self.assertEqual(len(passages), 1)
        self.assertEqual(passages[0]['heading'], '售后政策 / 退货')
        self.assertIn('7 天', passages[0]['text'])
        self.assertEqual(self.Chunk._search_public(self.space, '火星天气怎么样'), [])
        self.space.with_user(self.admin).action_qing_ai_public_disable()
        self.assertEqual(self.Chunk._search_public(self.space, question), [])

    def test_colloquial_question_and_followup_retrieve_the_policy(self):
        self.space.with_user(self.admin).action_qing_ai_public_enable()
        returns = self.Chunk._search_public(self.space, '这个用不上了还能退吗？')
        self.assertTrue(returns)
        self.assertIn('7 天', returns[0]['text'])
        dispatch = self.Chunk._search_public(self.space, '那大概要等多久？', previous='付款后什么时候发货？')
        self.assertTrue(dispatch)
        self.assertIn('48 小时', dispatch[0]['text'])

    def test_single_term_can_match_a_public_heading_exactly(self):
        self._publish('保养', '请在阴凉干燥处保存。')
        self.space.with_user(self.admin).action_qing_ai_public_enable()
        self.assertEqual(self.Chunk._search_public(self.space, '保养')[0]['title'], '保养')
        self.assertFalse(self.Chunk._search_public(self.space, '干燥'))

    def test_related_product_words_do_not_substitute_for_requested_subject(self):
        self._publish('陶瓷杯刻字与使用指南', '# 陶瓷杯刻字与使用指南\n\n'
                      '## 微波使用\n陶瓷杯可以放进微波炉。使用前取下金属杯盖。')
        self.space.with_user(self.admin).action_qing_ai_public_enable()
        self.assertFalse(self.Chunk._search_public(self.space, '陶瓷杯能刻上公司的名字吗？'))
        self.assertTrue(self.Chunk._search_public(self.space, '把瓷杯放微波炉里热一下行吗？'))

    def test_public_index_cannot_disclose_unapproved_or_unreadable_articles(self):
        domain = [('article_id', '=', self.article.id)]
        self.assertFalse(self.Chunk.sudo().search(domain))
        self.space.with_user(self.admin).action_qing_ai_public_enable()
        chunk = self.Chunk.sudo().search(domain, limit=1)
        self.assertTrue(chunk)
        with self.assertRaises(AccessError):
            chunk.with_user(self.other_admin).read(['content'])
        self.space.with_user(self.admin).action_qing_ai_public_disable()
        self.assertFalse(self.Chunk.sudo().search(domain))

    def test_excluded_and_republished_articles(self):
        self.space.with_user(self.admin).action_qing_ai_public_enable()
        options = self.space.with_user(self.admin).action_qing_ai_open_articles()
        option = self.env['qing.ai.knowledge.article.option'].browse(options['domain'][0][2])
        self.assertEqual(option.article_id, self.article)
        option.with_user(self.admin).write({'questions': '多久能发货\n什么时候发货'})
        self.assertTrue(self.Chunk._search_public(self.space, '什么时候发货'))
        option.with_user(self.admin).exclude = True
        self.assertEqual(self.Chunk._search_public(self.space, '签收后多久可以退货'), [])
        option.with_user(self.admin).exclude = False
        self._publish('After-sales policy', POLICY.replace('7 天', '15 天'), article=self.article)
        passages = self.Chunk._search_public(self.space, '签收后多久可以退货')
        self.assertIn('15 天', passages[0]['text'])
        self.assertEqual(passages[0]['revision_uuid'], self.article.sudo().published_revision_id.uuid)
        self.assertFalse(self.Chunk.sudo().search([
            ('article_id', '=', self.article.id),
            ('revision_id', '!=', self.article.sudo().published_revision_id.id),
        ]))
