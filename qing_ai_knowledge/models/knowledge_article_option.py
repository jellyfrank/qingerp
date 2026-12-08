"""Per-article settings for public AI answers, kept apart from the immutable article."""

from odoo import api, fields, models
from odoo.exceptions import AccessError


class QingAiKnowledgeArticleOption(models.Model):
    _name = 'qing.ai.knowledge.article.option'
    _description = 'Qing AI Public Article Option'
    _order = 'space_id, id'

    _article_unique = models.Constraint('UNIQUE(article_id)', 'An article can have only one public answer option.')

    @api.model
    def _ensure_for_spaces(self, spaces):
        """Return the options of the published articles in ``spaces``, creating missing ones."""
        Article = self.env['qing.knowledge.article'].sudo()
        articles = Article.search([('space_id', 'in', spaces.ids), ('lifecycle', '=', 'published')])
        existing = self.sudo().search([('article_id', 'in', articles.ids)])
        missing = articles - existing.article_id
        if missing:
            existing |= self.sudo().create([{'article_id': article.id} for article in missing])
        return existing

    @api.depends('article_id.published_revision_id.title')
    def _compute_title(self):
        for option in self:
            option.title = option.sudo().article_id.published_revision_id.title or ''

    article_id = fields.Many2one('qing.knowledge.article', required=True, ondelete='cascade', index=True)
    exclude = fields.Boolean(
        string='Not for Public Answers',
        help='Public AI assistants never use this article, even when its space is open.',
    )
    questions = fields.Text(
        string='Common Questions',
        help='One question per line, in the words visitors use. They help match visitor questions to this article.',
    )
    space_id = fields.Many2one(related='article_id.space_id', store=True, index=True)
    title = fields.Char(compute='_compute_title')

    @api.model_create_multi
    def create(self, vals_list):
        articles = self.env['qing.knowledge.article'].browse([vals['article_id'] for vals in vals_list])
        if not self.env.su:
            for article in articles:
                article._require_role(('manager',))
        articles.sudo().space_id._qing_ai_bump_public_epoch()
        options = super().create(vals_list)
        self.env['qing.ai.knowledge.chunk']._rebuild_for_articles(articles)
        return options

    def write(self, vals):
        if 'article_id' in vals:
            raise AccessError(self.env._('The article of a public answer option cannot be changed.'))
        articles = self.article_id
        if not self.env.su:
            for article in articles:
                article._require_role(('manager',))
        if {'questions', 'exclude'} & vals.keys():
            articles.sudo().space_id._qing_ai_bump_public_epoch()
            result = super().write(vals)
            self.env['qing.ai.knowledge.chunk']._rebuild_for_articles(articles)
            return result
        return super().write(vals)
