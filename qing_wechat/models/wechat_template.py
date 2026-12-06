import re

from odoo import api, fields, models

from ..services.messaging import template_keys


class WechatTemplate(models.Model):
    _name = 'qing.wechat.template'

    _description = 'WeChat Template Message'

    _order = 'name, id'

    _check_company_auto = True

    _remote_unique = models.Constraint('unique(account_id, remote_uid)', 'This template already exists.')

    def _notification_values(self, mapping, values):
        self.ensure_one()
        result = {}
        for key in template_keys(self.content):
            value = str(values.get(mapping.get(key)) or '')
            kind = re.sub(r'\d+$', '', key)
            limit = {'thing': 20, 'character_string': 32, 'const': 20, 'phone_number': 17,
                     'car_number': 8}.get(kind, 200)
            if kind == 'amount' and not re.fullmatch(r'[^\w\s]?[0-9]{1,10}(?:\.[0-9]{1,2})?元?', value):
                raise ValueError(f'Invalid amount for {key}')
            if not value or len(value) > limit:
                raise ValueError(f'Invalid value for {key}')
            result[key] = {'value': value}
        return result

    @api.depends('content')
    def _compute_keys(self):
        for template in self:
            template.keys = ', '.join(template_keys(template.content))

    @api.model
    def _sync_remote(self, account, items):
        """Mirror the account's private templates; templates removed in WeChat are archived."""
        Template = self.with_context(active_test=False)
        existing = {template.remote_uid: template for template in Template.search([('account_id', '=', account.id)])}
        seen = set()
        for item in items:
            uid = item.get('template_id')
            if not uid:
                continue
            seen.add(uid)
            values = {
                'active': True,
                'content': item.get('content') or '',
                'example': item.get('example') or False,
                'industry': ' / '.join(filter(None, [item.get('primary_industry'), item.get('deputy_industry')])) or False,
                'name': item.get('title') or uid,
            }
            if uid in existing:
                existing[uid].write(values)
            else:
                Template.create(dict(values, account_id=account.id, remote_uid=uid))
        stale = [template.id for uid, template in existing.items() if uid not in seen]
        Template.browse(stale).write({'active': False})

    account_id = fields.Many2one('qing.wechat.account', required=True, ondelete='cascade', index=True)

    active = fields.Boolean(default=True)

    company_id = fields.Many2one(related='account_id.company_id', store=True, index=True)

    content = fields.Text(readonly=True)

    example = fields.Text(readonly=True)

    industry = fields.Char(readonly=True)

    keys = fields.Char(compute='_compute_keys', help='Fields to fill when sending this template.')

    name = fields.Char(required=True, readonly=True)

    remote_uid = fields.Char(string='Template ID', required=True, readonly=True)
