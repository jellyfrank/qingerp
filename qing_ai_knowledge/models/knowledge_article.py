"""Keep the AI chunk index in step with what each article currently publishes."""

from odoo import models


class KnowledgeArticle(models.Model):
    _inherit = 'qing.knowledge.article'

    def write(self, vals):
        source_fields = {'published_revision_id', 'lifecycle', 'access_mode', 'ancestor_ids'}
        if source_fields & vals.keys() and self.env.su:
            self.space_id._qing_ai_bump_public_epoch()
        result = super().write(vals)
        if source_fields & vals.keys():
            affected = self
            if {'lifecycle', 'access_mode'} & vals.keys():
                affected |= self.sudo().search([('ancestor_ids', 'in', self.ids)])
            self.env['qing.ai.knowledge.chunk']._rebuild_for_articles(affected)
        return result
