from odoo import Command, api, fields, models

from odoo.addons.qing_whatsapp.services.business_templates import ORDER_CONFIRMED, ORDER_SHIPPED


class WhatsappTemplate(models.Model):
    _inherit = 'qing.whatsapp.template'

    @api.model
    def _business_template_values(self, account, code, title, language, components):
        values = super()._business_template_values(account, code, title, language, components)
        if code in (ORDER_CONFIRMED, ORDER_SHIPPED):
            values['sale_variable_ids'] = [
                Command.create({'component': 'body', 'position': 1, 'source': 'customer_company'}),
                Command.create({'component': 'body', 'position': 2, 'source': 'order'}),
            ]
        return values

    sale_variable_ids = fields.One2many('qing.whatsapp.template.variable', 'template_id', string='Sales variables')
