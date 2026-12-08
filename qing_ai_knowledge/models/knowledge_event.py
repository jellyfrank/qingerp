"""Record when a space starts or stops feeding public AI answers."""

from odoo import fields, models


class KnowledgeEvent(models.Model):
    _inherit = 'qing.knowledge.event'

    kind = fields.Selection(
        selection_add=[
            ('ai_public_on', 'AI public answers enabled'),
            ('ai_public_off', 'AI public answers disabled'),
        ],
        ondelete={'ai_public_on': 'cascade', 'ai_public_off': 'cascade'},
    )
