from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class WhatsappAccount(models.Model):
    _inherit = 'qing.whatsapp.account'

    def _eligible_cart_salesperson(self, user):
        self.ensure_one()
        return (
            user in self.operator_ids
            and user.active
            and not user.share
            and self.company_id in user.company_ids
            and user.has_group('qing_whatsapp.group_user')
            and user.has_group('sales_team.group_sale_salesman')
        )

    @api.constrains('cart_salesperson_id', 'catalog_uid', 'company_id', 'operator_ids')
    def _check_cart_salesperson(self):
        for account in self.filtered('cart_salesperson_id'):
            if not account.catalog_uid or not account.catalog_uid.isdecimal():
                raise ValidationError(_('Enter the Meta catalog ID to enable cart quotations.'))
            if not account._eligible_cart_salesperson(account.cart_salesperson_id):
                raise ValidationError(_('Choose an active WhatsApp operator with Sales access in this company.'))

    cart_salesperson_id = fields.Many2one(
        'res.users',
        string='Cart Quotation Salesperson',
        help='Assign a salesperson to create quotation drafts from this catalog. Leave empty to disable.',
        copy=False,
    )
