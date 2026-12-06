from odoo import fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    _qing_whatsapp_cart_contact_unique = models.Constraint(
        'unique (company_id, qing_whatsapp_cart_number)',
        'A WhatsApp cart contact already exists for this number in this company.',
    )

    qing_whatsapp_cart_number = fields.Char(
        readonly=True, copy=False, groups='base.group_system',
    )
