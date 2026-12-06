import json
import hashlib
import re

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from odoo.tools.misc import format_amount

from odoo.addons.qing_whatsapp.services.business_templates import INVOICE_ISSUED


class WhatsappCompose(models.TransientModel):
    _inherit = 'qing.whatsapp.compose'

    @api.depends('invoice_id', 'account_id')
    def _compute_invoice_whatsapp_options(self):
        Template = self.env['qing.whatsapp.template']
        for wizard in self:
            wizard.invoice_conversation_ids = False
            wizard.invoice_template_ids = False
            if not wizard.invoice_id:
                continue
            wizard.invoice_conversation_ids = wizard.invoice_id._qing_whatsapp_invoice_recipients()
            domain = [('account_id', '=', wizard.account_id.id), ('status', '=', 'APPROVED'),
                      ('category', '=', 'UTILITY'), ('quality', '!=', 'RED')]
            wizard.invoice_template_ids = Template.search(domain).filtered(lambda template: template._document_header())

    def _check_invoice_recipient(self):
        self.ensure_one()
        invoice = self.invoice_id
        conversation = self.conversation_id
        invoice._qing_check_invoice_recipient(conversation)
        if (self.sale_order_id or self.account_id != conversation.account_id
                or self.partner_id != invoice.partner_id or self.number != conversation.number):
            raise ValidationError(_('The selected conversation does not match the invoice recipient.'))

    def _prepare_invoice_preview(self):
        self._check_invoice_recipient()
        invoice = self.invoice_id
        saved_pdf = invoice.invoice_pdf_report_id
        if saved_pdf and saved_pdf.mimetype == 'application/pdf':
            saved_pdf.check_access('read')
            name, pdf = saved_pdf.name, saved_pdf.raw.content
        else:
            report = self.env['account.move.send']._get_default_pdf_report_id(invoice)
            name = invoice._get_invoice_report_filename(report=report)
            pdf, _kind = report.with_company(invoice.company_id)._render_qweb_pdf(report.id, res_ids=invoice.ids)
        attachment = self.env['ir.attachment'].create({
            'name': name, 'raw': pdf, 'mimetype': 'application/pdf', 'res_model': self._name, 'res_id': self.id,
        })
        self.sudo().write({
            'attachment_id': attachment.id, 'invoice_pdf_checksum': attachment.checksum,
            'invoice_snapshot_at': invoice.write_date, 'body': _('Please find invoice %s attached.', invoice.name),
        })
        self._onchange_invoice_conversation()

    @api.onchange('conversation_id')
    def _onchange_invoice_conversation(self):
        if not self.invoice_id or not self.conversation_id:
            return
        conversation = self.conversation_id
        self.account_id = conversation.account_id
        self.number = conversation.number
        self.kind = 'document'
        self.template_id = False
        if not conversation._window_open():
            self.kind = 'template'
            templates = self.invoice_template_ids.filtered(lambda t: t.name == INVOICE_ISSUED)
            partner_lang = self.invoice_id.partner_id.lang or self.env.lang
            self.template_id = (templates.filtered(lambda t: t.language == partner_lang) or templates)[:1]
        self._onchange_invoice_template()

    @api.onchange('template_id')
    def _onchange_invoice_template(self):
        if not self.invoice_id:
            return
        invoice = self.invoice_id
        self.parameter_values = False
        if self.template_id.name == INVOICE_ISSUED:
            company_name = ' '.join((invoice.commercial_partner_id.name or invoice.partner_id.display_name).split())
            self.parameter_values = '\n'.join((company_name, invoice.name))

    def _check_invoice_preview(self):
        self._check_invoice_recipient()
        if (not self.invoice_pdf_checksum or self.attachment_id.checksum != self.invoice_pdf_checksum
                or self.invoice_snapshot_at != self.invoice_id.write_date):
            raise ValidationError(_('The invoice or its PDF changed. Open a new preview before sending.'))
        if self.kind not in ('document', 'template'):
            raise ValidationError(_('Send the invoice as a PDF or an approved document template.'))
        if self.kind == 'template':
            if self.template_id not in self.invoice_template_ids:
                raise ValidationError(_('Choose an approved template with a document header for this invoice.'))
            if self.template_id.name == INVOICE_ISSUED:
                self._onchange_invoice_template()

    def _check_sale_recipient(self):
        self.ensure_one()
        order = self.sale_order_id
        conversation = self.conversation_id
        if not conversation:
            raise ValidationError(_('The quotation must be sent through a WhatsApp conversation linked to its customer.'))
        order._qing_check_send(conversation)
        self.account_id._assert_operator()
        number = self.number and self.env['qing.whatsapp.conversation']._normalize_number(self.number)
        if (self.account_id != conversation.account_id or self.partner_id != order.partner_id
                or (number or False) != (conversation.number or False)):
            raise ValidationError(_('The selected conversation does not match the quotation recipient.'))

    def _requires_first_contact_authorization(self, conversation):
        # Quotation messages keep their existing customer and document checks.
        return not self.sale_order_id and super()._requires_first_contact_authorization(conversation)

    def _sale_portal_url(self):
        order = self.sale_order_id
        return order.get_base_url() + order.get_portal_url()

    def _sale_fingerprint(self):
        order = self.sale_order_id
        values = [order.write_date, order.partner_id.write_date, order.amount_total,
                  [(line.id, line.write_date) for line in order.order_line.sorted('id')]]
        return hashlib.sha256(json.dumps(values, default=str).encode()).hexdigest()

    def _prepare_sale_preview(self):
        self._check_sale_recipient()
        order = self.sale_order_id
        link = self._sale_portal_url()
        values = {
            'sale_snapshot_at': order.write_date,
            'sale_snapshot_hash': self._sale_fingerprint(),
        }
        if self.sale_payment_link:
            order._qing_check_payment_link()
            values['body'] = _('%(customer)s, please pay quotation %(order)s here: %(url)s',
                               customer=order.partner_id.name, order=order.name, url=link)
        else:
            pdf, _type = self.env['ir.actions.report']._render_qweb_pdf('sale.action_report_saleorder', res_ids=order.ids)
            attachment = self.env['ir.attachment'].create({
                'name': '%s.pdf' % order.name,
                'raw': pdf,
                'mimetype': 'application/pdf',
                'res_model': self._name,
                'res_id': self.id,
            })
            values.update({
                'attachment_id': attachment.id,
                'body': _('%(customer)s, quotation %(order)s: %(total)s. View your quotation: %(url)s',
                          customer=order.partner_id.name, order=order.name,
                          total=format_amount(self.env, order.amount_total, order.currency_id), url=link),
            })
        self.sudo().write(values)
        self._fill_sale_variables()

    def _fill_sale_variables(self):
        if not self.sale_order_id or not self.template_id:
            return
        self._check_sale_recipient()
        if self.template_id.account_id != self.account_id:
            raise ValidationError(_('Select a template for this account.'))
        order = self.sale_order_id
        sources = {'customer': order.partner_id.name, 'customer_company': order.partner_id.commercial_partner_id.name,
            'order': order.name,
            'total': format_amount(self.env, order.amount_total, order.currency_id),
            'currency': order.currency_id.name, 'company': order.company_id.name,
            'portal_url': self._sale_portal_url()}
        mapped = {(v.component, v.position): sources.get(v.source) for v in self.template_id.sale_variable_ids}
        if any(value is None for value in mapped.values()):
            raise ValidationError(_('This template maps fields that only automatic order updates can fill. Choose another template.'))
        values = {}
        for definition in json.loads(self.template_id.components_json or '[]'):
            section = definition.get('type', '').lower()
            if section not in ('body', 'header'):
                continue
            slots = sorted(set(map(int, re.findall(r'\{\{(\d+)\}\}', definition.get('text', '')))))
            if any((section, slot) not in mapped for slot in slots):
                raise ValidationError(_('Configure a sales field mapping for every template placeholder.'))
            values['parameter_values' if section == 'body' else 'header_value'] = '\n'.join(mapped[section, slot] for slot in slots)
        self.update(values)

    def _after_enqueue(self, message):
        super()._after_enqueue(message)
        if self.invoice_id:
            message.sudo().invoice_id = self.invoice_id
            message._preflight()
        if not self.sale_order_id:
            return
        self._check_sale_recipient()
        message.sudo().sale_order_id = self.sale_order_id
        message._preflight()
        self.sale_order_id.qing_conversation_id = message.conversation_id
        note = (_('WhatsApp payment link queued for %s.', self.number) if self.sale_payment_link
                else _('WhatsApp quotation queued for %s.', self.number))
        self.sale_order_id.message_post(body=note, subtype_xmlid='mail.mt_note')

    @api.onchange('template_id')
    def _onchange_sale_template(self):
        self._fill_sale_variables()

    invoice_conversation_ids = fields.Many2many('qing.whatsapp.conversation', compute='_compute_invoice_whatsapp_options')
    invoice_id = fields.Many2one('account.move', string='Customer Invoice', readonly=True)
    invoice_pdf_checksum = fields.Char(readonly=True)
    invoice_snapshot_at = fields.Datetime(readonly=True)
    invoice_template_ids = fields.Many2many('qing.whatsapp.template', compute='_compute_invoice_whatsapp_options')
    sale_order_id = fields.Many2one('sale.order', readonly=True)
    sale_payment_link = fields.Boolean(readonly=True)
    sale_snapshot_at = fields.Datetime(readonly=True)
    sale_snapshot_hash = fields.Char(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(v.get('sale_order_id') and
                any(v.get(k) for k in ('attachment_id', 'sale_snapshot_at', 'sale_snapshot_hash', 'upload_data')) for v in vals_list):
            raise ValidationError(_('Generate the quotation preview before sending.'))
        wizards = super().create(vals_list)
        if not self.env.su and any(wizard.attachment_id or wizard.upload_data or wizard.invoice_pdf_checksum
                                   or wizard.invoice_snapshot_at for wizard in wizards.filtered('invoice_id')):
            raise ValidationError(_('Generate the invoice PDF from the invoice before sending.'))
        return wizards

    def write(self, vals):
        if not self.env.su and (self.invoice_id or vals.get('invoice_id')) and set(vals) & {
                'invoice_id', 'invoice_snapshot_at', 'invoice_pdf_checksum', 'attachment_id', 'upload_data'}:
            raise ValidationError(_('Open the invoice preview to replace its PDF.'))
        if not self.env.su and (self.sale_order_id or vals.get('sale_order_id')) and set(vals) & {
                'sale_order_id', 'sale_payment_link', 'sale_snapshot_at', 'sale_snapshot_hash', 'attachment_id', 'upload_data'}:
            raise ValidationError(_('Use Refresh quotation to replace the generated PDF.'))
        return super().write(vals)

    def action_preview_invoice_pdf(self):
        self._check_invoice_recipient()
        if not self.attachment_id or self.attachment_id.checksum != self.invoice_pdf_checksum:
            raise ValidationError(_('Open the invoice preview to replace its PDF.'))
        return {'type': 'ir.actions.act_url', 'url': '/web/content/%s?download=false' % self.attachment_id.id,
                'target': 'new'}

    def action_refresh_sale_preview(self):
        self._prepare_sale_preview()
        return {'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
                'view_mode': 'form', 'target': 'new'}

    def action_send(self):
        if self.invoice_id:
            self._check_invoice_preview()
        if self.sale_order_id:
            self._check_sale_recipient()
            if self.sale_snapshot_hash != self._sale_fingerprint():
                raise ValidationError(_('The quotation changed. Refresh the PDF and review it before sending.'))
            if self.sale_payment_link:
                self.sale_order_id._qing_check_payment_link()
                link = self._sale_portal_url()
                if self.kind == 'template':
                    self._fill_sale_variables()
                    values = (self.parameter_values or '').splitlines() + [self.header_value]
                    if link not in values:
                        raise ValidationError(_('Select an approved template with a quotation payment link.'))
                elif self.kind != 'text' or link not in (self.body or ''):
                    raise ValidationError(_('Include the quotation payment link or use an approved template.'))
                return super().action_send()
            if self.kind not in ('document', 'template'):
                raise ValidationError(_('Send the quotation as a PDF or an approved document template.'))
            if self.kind == 'template':
                headers = [c for c in json.loads(self.template_id.components_json or '[]') if c.get('type') == 'HEADER']
                if not headers or headers[0].get('format') != 'DOCUMENT':
                    raise ValidationError(_('Choose an approved template with a document header for this quotation.'))
        return super().action_send()
