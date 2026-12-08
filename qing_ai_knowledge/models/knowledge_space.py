"""Spaces that an administrator opened for answers to outside visitors."""

from uuid import uuid4

from odoo import fields, models
from odoo.exceptions import AccessError


class KnowledgeSpace(models.Model):
    _inherit = 'qing.knowledge.space'

    def _qing_ai_set_public(self, enabled):
        """
        Open or close spaces for public AI answers.

        Only a system administrator who manages the space may change it; every change is
        recorded as a knowledge event.

        :param enabled: True to let public AI assistants answer from the spaces
        """
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(self.env._('Only system administrators can open spaces for public AI answers.'))
        for space in self:
            space._lock_policy()
            space._require_role(('manager',))
            space.invalidate_recordset(['qing_ai_public'])
            if space.qing_ai_public == enabled:
                continue
            space.sudo().write({'qing_ai_public': enabled})
            self.env['qing.knowledge.event'].sudo().create({
                'space_id': space.id, 'actor_id': self.env.uid,
                'kind': 'ai_public_on' if enabled else 'ai_public_off',
                'operation_uuid': str(uuid4()), 'policy_epoch': space.policy_epoch,
            })
        return True

    def write(self, vals):
        result = super().write(vals)
        if {'active', 'qing_ai_public'} & vals.keys():
            self.env['qing.ai.knowledge.chunk']._rebuild_for_spaces(self)
        return result

    def _qing_ai_bump_public_epoch(self):
        # A policy change must also change the row that final delivery locks.
        for space in self.sorted('id'):
            space._lock_policy()
            space.invalidate_recordset(['qing_ai_public_epoch'])
            space.sudo().qing_ai_public_epoch += 1

    qing_ai_public_epoch = fields.Integer(copy=False)
    qing_ai_public = fields.Boolean(
        string='AI Public Answers', readonly=True, copy=False, index=True,
        help='Public AI assistants, such as the website live chat, may answer outside visitors '
             'from the published articles of this space.',
    )

    def action_qing_ai_public_enable(self):
        return self._qing_ai_set_public(True)

    def action_qing_ai_public_disable(self):
        return self._qing_ai_set_public(False)

    def action_qing_ai_open_articles(self):
        """Open the public answer options of the published articles in this space."""
        self.ensure_one()
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(self.env._('Only system administrators can manage public AI articles.'))
        self._require_role(('manager',))
        options = self.env['qing.ai.knowledge.article.option']._ensure_for_spaces(self)
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Public Articles'),
            'res_model': 'qing.ai.knowledge.article.option',
            'view_mode': 'list',
            'domain': [('id', 'in', options.ids)],
            'context': {'create': False},
        }
