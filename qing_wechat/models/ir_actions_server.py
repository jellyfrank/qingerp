import logging

from odoo import api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.qing_base.tools.channel_queue import snapshot_digest


_logger = logging.getLogger(__name__)

MAX_VALUE_LENGTH = 200


class IrActionsServer(models.Model):
    _inherit = 'ir.actions.server'

    @api.constrains('state', 'model_id', 'qing_wechat_partner_path')
    def _check_qing_wechat_partner_path(self):
        for action in self.filtered(lambda record: record.state == 'qing_wechat_template'):
            model = self.env[action.model_id.model]
            for name in filter(None, (action.qing_wechat_partner_path or '').strip().split('.')):
                field = model._fields.get(name)
                if not field or not field.relational:
                    raise ValidationError(self.env._('"%s" is not a relational field path.', action.qing_wechat_partner_path))
                model = self.env[field.comodel_name]
            if model._name != 'res.partner':
                raise ValidationError(self.env._('The recipient field must lead to a contact.'))

    @api.depends('model_id', 'state')
    def _compute_qing_wechat_template_id(self):
        for action in self:
            if action.state != 'qing_wechat_template':
                action.qing_wechat_template_id = False

    def _generate_action_name(self):
        self.ensure_one()
        if self.state == 'qing_wechat_template' and self.qing_wechat_template_id:
            return self.env._('Send WeChat template "%s"', self.qing_wechat_template_id.name)
        return super()._generate_action_name()

    def _get_warning_messages(self):
        self.ensure_one()
        warnings = super()._get_warning_messages()
        if self.state == 'qing_wechat_template':
            if not self.qing_wechat_template_id:
                warnings.append(self.env._('Choose the WeChat template to send.'))
            filled = {line.key for line in self.qing_wechat_value_ids if line.value}
            missing = set((self.qing_wechat_template_id.keys or '').split(', ')) - filled - {''}
            if missing:
                warnings.append(self.env._('Fill these template fields: %s', ', '.join(sorted(missing))))
        return warnings

    @api.model
    def _warning_depends(self):
        return super()._warning_depends() + ['qing_wechat_template_id', 'qing_wechat_value_ids.key',
                                             'qing_wechat_value_ids.value']

    def _name_depends(self):
        return [*super()._name_depends(), 'qing_wechat_template_id']

    def _qing_wechat_partners(self, record):
        """Contacts a record refers to through ``qing_wechat_partner_path``."""
        path = (self.qing_wechat_partner_path or '').strip()
        partners = record.mapped(path) if path else record
        return partners if partners._name == 'res.partner' else self.env['res.partner']

    def _qing_wechat_render(self, records):
        """Render each value line once for all records: ``{key: {res_id: text}}``."""
        Render = self.env['mail.render.mixin']
        rendered = {}
        for line in self.qing_wechat_value_ids:
            rendered[line.key] = Render._render_template(line.value or '', records._name, records.ids,
                                                         engine='inline_template')
        url = {}
        if self.qing_wechat_url:
            url = Render._render_template(self.qing_wechat_url, records._name, records.ids, engine='inline_template')
        return rendered, url

    def _run_action_qing_wechat_template_multi(self, eval_context=None):
        template = self.qing_wechat_template_id
        records = eval_context.get('records') or eval_context.get('record')
        if not self.qing_wechat_legacy_enabled or not template.active or not records or self._is_recompute():
            return False
        rendered, urls = self._qing_wechat_render(records)
        Binding = self.env['qing.wechat.binding'].sudo()
        Message = self.env['qing.wechat.message']
        for record in records:
            partners = self._qing_wechat_partners(record)
            subscriptions = Binding.search([('account_id', '=', template.account_id.id),
                                            ('partner_id', 'in', partners.ids), ('state', '=', 'confirmed')])
            data = {key: {'value': str(values.get(record.id) or '')[:MAX_VALUE_LENGTH]} for key, values in rendered.items()}
            for binding in subscriptions:
                if not binding._can_notify('legacy'):
                    continue
                key = snapshot_digest(['legacy', self.id, record._name, record.id, str(record.write_date), binding.id])
                Message._enqueue(binding.follower_id, 'template', key, template.name, binding=binding,
                                 payload={'template': template.remote_uid, 'variables': data,
                                          'scenario': 'legacy', 'url': urls.get(record.id)})
        return False

    qing_wechat_legacy_enabled = fields.Boolean(
        help='Enable only after verifying that the recipient field identifies the customer who consented.')

    qing_wechat_partner_path = fields.Char(
        string='Recipient field', default='partner_id',
        help='Field of the record that holds the contact, e.g. partner_id. Leave empty when the record is the contact.')

    qing_wechat_template_id = fields.Many2one('qing.wechat.template', string='WeChat template',
                                              compute='_compute_qing_wechat_template_id', store=True, readonly=False,
                                              ondelete='restrict')

    qing_wechat_url = fields.Char(string='Link', help='Optional page opened from the message, e.g. {{ object.get_portal_url() }}.')

    qing_wechat_value_ids = fields.One2many('qing.wechat.template.value', 'action_id', string='Template fields')

    state = fields.Selection(selection_add=[('qing_wechat_template', 'Send WeChat template message')],
                             ondelete={'qing_wechat_template': lambda rows: rows.write({'state': 'code', 'code': ''})})

    @api.onchange('qing_wechat_template_id')
    def _onchange_qing_wechat_template_id(self):
        keys = [key for key in (self.qing_wechat_template_id.keys or '').split(', ') if key]
        existing = {line.key: line.value for line in self.qing_wechat_value_ids}
        self.qing_wechat_value_ids = [(5, 0, 0)] + [(0, 0, {'key': key, 'value': existing.get(key, '')}) for key in keys]
