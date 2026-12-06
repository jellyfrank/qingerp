import json
import re

from lxml.builder import E

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import file_open

from ..services.business_templates import INVOICE_ISSUED
from ..services.cloud_api import CloudError

TEMPLATE_CATEGORIES = [('MARKETING', 'Marketing'), ('UTILITY', 'Utility'), ('AUTHENTICATION', 'Authentication')]

TEMPLATE_APPROVAL_STAGES = [
    ('DRAFT', 'Draft'),
    ('PENDING', 'In Review'),
    ('APPROVED', 'Approved'),
    ('REJECTED', 'Rejected'),
    ('IN_APPEAL', 'In Appeal'),
    ('PAUSED', 'Paused'),
    ('DISABLED', 'Disabled'),
    ('LIMIT_EXCEEDED', 'Limit Exceeded'),
    ('ARCHIVED', 'Archived'),
    ('PENDING_DELETION', 'Pending Deletion'),
    ('DELETED', 'Deleted'),
    ('UNKNOWN', 'Unknown approval status'),
]
TEMPLATE_APPROVAL_CODES = frozenset(dict(TEMPLATE_APPROVAL_STAGES))


class WhatsappTemplate(models.Model):
    _name = 'qing.whatsapp.template'

    _description = 'WhatsApp Template'

    _inherit = ['mail.thread']
    _rec_names_search = ['title', 'name']

    _template_unique = models.Constraint('unique(account_id, name, language)', 'This template language exists.')

    @api.depends('status')
    def _compute_approval_stage(self):
        for template in self:
            code = template.status
            template.approval_stage = code if code in TEMPLATE_APPROVAL_CODES else 'UNKNOWN'

    @api.depends('title', 'name')
    def _compute_display_name(self):
        for template in self:
            template.display_name = template.title or template.name

    @api.model
    def _get_default_search_view(self):
        return E.search(E.field(name='display_name', string=_('Template Name or Code')), string=self._description)

    @api.depends('components_json')
    def _compute_preview(self):
        for template in self:
            try:
                definition = json.loads(template.components_json or '[]')
            except (TypeError, ValueError):
                definition = []
            texts = []
            labels = []
            for component in definition if isinstance(definition, list) else []:
                if not isinstance(component, dict):
                    continue
                kind = str(component.get('type', '')).upper()
                if kind in ('HEADER', 'BODY', 'FOOTER') and isinstance(component.get('text'), str):
                    texts.append(component['text'])
                if kind != 'BUTTONS' or not isinstance(component.get('buttons'), list):
                    continue
                for button in component['buttons']:
                    if isinstance(button, dict) and isinstance(button.get('text'), str):
                        labels.append(button['text'])
            template.preview_text = '\n\n'.join(texts)
            template.preview_buttons = '\n'.join(labels)

    @api.model
    def _sync_remote(self, account, item):
        domain = [('account_id', '=', account.id), ('name', '=', item['name']), ('language', '=', item['language'])]
        record = self.search(domain, limit=1)
        values = {'account_id': account.id, 'name': item['name'], 'language': item['language'],
                  'remote_uid': item['id'], 'status': item.get('status', 'UNKNOWN'),
                  'category': item.get('category', 'UTILITY'),
                  'components_json': json.dumps(item.get('components', []), ensure_ascii=False),
                  'quality': (item.get('quality_score') or {}).get('score', 'UNKNOWN')}
        if record:
            record.write(values)
            return record
        return self.create(values)

    @api.model
    def _business_template_values(self, account, code, title, language, components):
        return {
            'account_id': account.id, 'name': code, 'title': title, 'language': language,
            'category': 'UTILITY', 'components_json': json.dumps(components, ensure_ascii=False),
        }

    def _document_header(self):
        self.ensure_one()
        return next((part for part in json.loads(self.components_json or '[]')
                     if part.get('type') == 'HEADER' and part.get('format') == 'DOCUMENT'), None)

    def _submission_components(self, client):
        components = json.loads(self.components_json)
        if self.name != INVOICE_ISSUED or not self._document_header():
            return components
        header = next(part for part in components if part.get('type') == 'HEADER')
        if header.get('example', {}).get('header_handle'):
            return components
        try:
            app_id = self.account_id.app_uid or client.request('GET', 'app', params={'fields': 'id'}).get('id')
        except CloudError as error:
            raise UserError(_('Enter the Meta App ID on the WhatsApp account to submit the invoice template.')) from error
        if not app_id:
            raise UserError(_('Enter the Meta App ID on the WhatsApp account to submit the invoice template.'))
        with file_open('qing_whatsapp/data/template_invoice_example.pdf', 'rb') as sample:
            try:
                handle = client.upload_template_sample(str(app_id), 'invoice-example.pdf', sample.read())
            except CloudError as error:
                raise UserError(_('Could not upload the example invoice to Meta (code %s).', error.code)) from error
        header['example'] = {'header_handle': [handle]}
        return components

    def _check_submission_access(self):
        self.check_access('write')
        if not self.env.user.has_group('qing_whatsapp.group_manager'):
            raise AccessError(_('Only managers may submit templates.'))
        for account in self.account_id:
            account._assert_operator()

    def _submit_draft(self):
        self.ensure_one()
        if not self.try_lock_for_update():
            raise UserError(_('This template is being submitted. Refresh its approval status.'))
        self.invalidate_recordset(['status', 'remote_uid'])
        if self.status != 'DRAFT' or self.remote_uid:
            return False
        client = self.account_id._client()
        components = self._submission_components(client)
        try:
            data = client.request('POST', self.account_id.waba_uid + '/message_templates', payload={
                'name': self.name, 'language': self.language, 'category': self.category, 'components': components,
            })
        except CloudError as error:
            if not error.uncertain:
                raise ValidationError(_('Template submission result is unavailable (code %s). Synchronize before submitting again.', error.code)) from error
            data = {}
        if not data.get('id'):
            self.sudo().status = 'UNKNOWN'
            return None
        self.sudo().write({'remote_uid': data['id'], 'status': data.get('status', 'PENDING')})
        return True

    def _prepare_payload(self, components):
        self.ensure_one()
        if self.status != 'APPROVED' or self.quality == 'RED':
            raise ValidationError(_('The template is not approved or has poor quality.'))
        if not isinstance(components, list) or any(not isinstance(c, dict) for c in components):
            raise ValidationError(_('Template parameters must be a JSON list.'))
        return {'name': self.name, 'language': {'code': self.language}, 'components': components}

    @api.constrains('name', 'components_json')
    def _check_definition(self):
        for template in self:
            if not re.fullmatch(r'[a-z0-9_]+', template.name or ''):
                raise ValidationError(_('Use lowercase letters, numbers and underscores in template codes.'))
            try:
                components = json.loads(template.components_json or '[]')
                if not isinstance(components, list):
                    raise ValueError()
            except (ValueError, TypeError) as exc:
                raise ValidationError(_('Components must be a JSON list.')) from exc

    account_id = fields.Many2one('qing.whatsapp.account', required=True, ondelete='restrict')

    approval_stage = fields.Selection(TEMPLATE_APPROVAL_STAGES, string='Approval Status',
                                      compute='_compute_approval_stage')

    category = fields.Selection(TEMPLATE_CATEGORIES, default='UTILITY', required=True)

    company_id = fields.Many2one(related='account_id.company_id', store=True, index=True)

    components_json = fields.Text(default='[]', required=True)

    language = fields.Char(default='en_US', required=True)

    name = fields.Char(string='Template Code', required=True)

    preview_buttons = fields.Text(string='Buttons', compute='_compute_preview')

    preview_text = fields.Text(string='Message preview', compute='_compute_preview')

    quality = fields.Char(default='UNKNOWN', readonly=True)

    remote_uid = fields.Char(readonly=True)

    status = fields.Char(default='DRAFT', readonly=True, tracking=True)

    title = fields.Char(string='Template Name')

    def write(self, vals):
        if not self.env.su and set(vals) & {'status', 'quality', 'remote_uid'}:
            raise AccessError(_('Template approval is managed by Meta.'))
        if not self.env.su and set(vals) & {'name', 'language', 'category', 'components_json', 'account_id'}:
            vals = dict(vals, status='DRAFT')
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(set(v) & {'status', 'quality', 'remote_uid'} for v in vals_list):
            raise AccessError(_('Template approval is managed by Meta.'))
        return super().create(vals_list)

    def action_submit(self):
        self.ensure_one()
        self._check_submission_access()
        result = self._submit_draft()
        if result is False:
            raise UserError(_('Only unsubmitted drafts can be sent for review.'))
        if result is None:
            return self.account_id._qing_notify(
                _('Meta did not confirm submission. Synchronize templates before trying again.'),
                notification_type='warning',
            )

    def action_submit_batch(self):
        self._check_submission_access()
        submitted = skipped = 0
        warnings = []
        for template in self.sorted('id'):
            try:
                with self.env.cr.savepoint():
                    result = template._submit_draft()
            except UserError as error:
                warnings.append('%s — %s' % (template.display_name, error))
                continue
            if result is None:
                warnings.append(_('%s — Synchronize templates to confirm the submission.', template.display_name))
            else:
                submitted += int(result)
                skipped += int(not result)
        message = _('Submitted: %(submitted)s. Skipped: %(skipped)s. Need attention: %(warnings)s.',
                    submitted=submitted, skipped=skipped, warnings=len(warnings))
        if warnings:
            message += '\n' + '\n'.join(warnings)
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'title': _('Meta Template Review'), 'message': message,
                       'type': 'warning' if warnings else 'success', 'sticky': bool(warnings),
                       'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'}},
        }
