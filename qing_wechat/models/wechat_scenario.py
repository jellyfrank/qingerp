from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from odoo.addons.qing_base.tools.channel_queue import snapshot_digest

from .wechat_binding import SCENARIOS

EXAMPLE_VALUES = {
    'customer': 'Example Customer', 'order': 'SO001', 'amount': '¥100.00', 'date': '2026-01-01 12:00',
    'status': 'Confirmed', 'salesperson': 'Example Agent', 'tracking': 'TRACK01', 'carrier': 'Example Carrier',
}


class WechatScenario(models.Model):
    _name = 'qing.wechat.scenario'
    _description = 'WeChat Notification Scenario'

    _scenario_unique = models.Constraint('unique(account_id, event)', 'Configure each scenario once per account.')

    @api.model
    def _notify(self, event, event_key, partner, company, *, values=None, binding=None):
        Scenario = self.sudo()
        Message = self.env['qing.wechat.message']
        subscriptions = binding.sudo() if binding else self.env['qing.wechat.binding'].sudo().search([
            ('partner_id', '=', partner.id), ('company_id', '=', company.id), ('state', '=', 'confirmed'),
        ])
        scenarios = Scenario.search([('event', '=', event), ('account_id', 'in', subscriptions.account_id.ids),
                                     ('active', '=', True), ('template_id.active', '=', True)])
        by_account = {row.account_id: row for row in scenarios}
        values = dict(values or {}, customer=partner.name or '')
        for subscription in subscriptions:
            scenario = by_account.get(subscription.account_id)
            if not scenario or not subscription._can_notify(event):
                continue
            template = scenario.template_id
            try:
                data = template._notification_values(scenario.field_sources or {}, values)
            except ValueError:
                # The chosen template must match the enabled service scenario.
                continue
            key = snapshot_digest([event, event_key, subscription.follower_id.id])
            Message._enqueue(subscription.follower_id, 'template', key, template.name, binding=subscription,
                             payload={'template': template.remote_uid, 'variables': data, 'scenario': event})

    @api.depends('field_sources')
    def _compute_mapping_text(self):
        for scenario in self:
            scenario.mapping_text = '\n'.join(f'{key} = {value}' for key, value in (scenario.field_sources or {}).items())

    def _inverse_mapping_text(self):
        for scenario in self:
            mapping = {}
            for line in (scenario.mapping_text or '').splitlines():
                key, separator, source = line.partition('=')
                if not line.strip():
                    continue
                if not separator or not key.strip() or source.strip() not in EXAMPLE_VALUES:
                    raise ValidationError(self.env._('Enter one template field and source per line, for example thing1 = customer.'))
                mapping[key.strip()] = source.strip()
            scenario.field_sources = mapping

    def _example_data(self):
        self.ensure_one()
        try:
            return self.template_id._notification_values(self.field_sources or {}, EXAMPLE_VALUES)
        except ValueError as exc:
            raise UserError(self.env._('Check the template field mapping: %s', str(exc))) from exc

    def action_preview(self):
        data = self._example_data()
        text = '\n'.join(f'{key}: {value["value"]}' for key, value in data.items())
        return self._qing_notify(text, title=self.template_id.name, sticky=True)

    def action_send_test(self):
        self.ensure_one()
        self.check_access('write')
        binding = self.env['qing.wechat.binding'].sudo().search([
            ('user_id', '=', self.env.uid), ('account_id', '=', self.account_id.id), ('state', '=', 'confirmed'),
        ], limit=1)
        if not binding._can_notify(self.event):
            raise UserError(self.env._('Bind your own WeChat account and enable this notification before testing.'))
        self.env['qing.wechat.message']._enqueue(binding.follower_id, 'template', uuid4().hex,
                                                self.template_id.name, binding=binding,
                                                payload={'template': self.template_id.remote_uid,
                                                         'variables': self._example_data(), 'scenario': self.event})
        return self._qing_notify(self.env._('Test message queued.'), notification_type='success')

    account_id = fields.Many2one('qing.wechat.account', required=True, ondelete='cascade')
    active = fields.Boolean(default=False)
    company_id = fields.Many2one(related='account_id.company_id', store=True)
    event = fields.Selection(SCENARIOS, required=True)
    field_sources = fields.Json(help='Map template placeholders to event values such as order, amount, or tracking.')
    mapping_text = fields.Text(compute='_compute_mapping_text', inverse='_inverse_mapping_text',
                               help='One mapping per line, for example thing1 = customer. Sources: customer, order, amount, date, status, salesperson, tracking, carrier.')
    template_id = fields.Many2one('qing.wechat.template', required=True, ondelete='restrict',
                                  domain="[('account_id', '=', account_id)]")

    @api.constrains('template_id', 'account_id')
    def _check_template_account(self):
        if any(row.template_id.account_id != row.account_id for row in self):
            raise ValidationError(self.env._('Choose a template from the same Official Account.'))
