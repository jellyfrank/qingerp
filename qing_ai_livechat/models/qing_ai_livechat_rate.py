from datetime import timedelta

from odoo import api, fields, models
from odoo.tools import SQL


class QingAiLivechatRate(models.Model):
    _name = 'qing.ai.livechat.rate'
    _description = 'AI live chat rate limit identity'
    _log_access = False

    _key_unique = models.Constraint('UNIQUE(key)', 'A rate limit identity must be unique.')

    key = fields.Char(required=True)
    last_notice_at = fields.Datetime()
    touched_at = fields.Datetime(required=True, index=True)

    @api.model
    def _touch(self, keys, now):
        ids = []
        for key in sorted(keys):
            self.env.cr.execute(SQL("""
                INSERT INTO qing_ai_livechat_rate (key, touched_at)
                VALUES (%s, %s)
                ON CONFLICT (key) DO UPDATE SET touched_at = EXCLUDED.touched_at
                RETURNING id
                """, key, now))
            ids.append(self.env.cr.fetchone()[0])
        return self.browse(ids)

    def _allow_notice(self, now):
        if any(record.last_notice_at and record.last_notice_at > now - timedelta(minutes=10) for record in self):
            return False
        self.write({'last_notice_at': now})
        return True

    @api.autovacuum
    def _gc_rate_identities(self):
        records = self.sudo().search([('touched_at', '<', fields.Datetime.now() - timedelta(days=1))], limit=1001)
        records[:1000].unlink()
        return min(1000, len(records)), len(records) > 1000
