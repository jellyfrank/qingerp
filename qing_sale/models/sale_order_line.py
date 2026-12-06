from odoo import api, fields, models
from odoo.exceptions import AccessError


HISTORY_ORDER = 'qing_quotation_document_date desc, id desc'
HISTORY_LIMIT = 50
HISTORY_STATES = ('draft', 'sent', 'sale')


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    @api.model
    def _qing_quotation_history_domain(self, partner, company):
        domain = [
            ('order_partner_id', 'child_of', partner.id),
            ('company_id', '=', company.id),
            ('state', 'in', HISTORY_STATES),
            ('display_type', '=', False),
            ('is_downpayment', '=', False),
            ('product_id', '!=', False),
        ]
        if company.sale_discount_product_id:
            domain.append(('product_id', '!=', company.sale_discount_product_id.id))
        return domain

    def _qing_quotation_history_row(self, reference_unit, states):
        self.ensure_one()
        unit = self.product_uom_id
        comparable_price = None
        if self.product_uom_qty > 0 and unit and reference_unit and unit._has_common_reference(reference_unit):
            comparable_price = unit._compute_price(self.price_reduce_taxexcl, reference_unit)
        return {
            'id': self.id,
            'order_id': self.order_id.id,
            'document': self.order_id.name,
            'date': fields.Datetime.to_string(self.order_id.date_order),
            'status': states[self.state],
            'quantity': self.product_uom_qty,
            'unit': unit.display_name or '',
            'price_unit': self.price_unit,
            'discount': self.discount,
            'comparable_price': comparable_price,
        }

    qing_quotation_document_date = fields.Datetime(
        related='order_id.date_order', string='Document Date', store=True, index=True,
    )

    @api.model
    def qing_get_quotation_history(self, partner_id, product_id, company_id, currency_id, order_id=False):
        """Read the latest comparable customer prices, including from an unsaved quotation."""
        company = self.env['res.company'].browse(company_id)
        if not self.env.user.has_group('sales_team.group_sale_salesman') or company not in self.env.companies:
            raise AccessError(self.env._('You cannot view quotation history for this company.'))
        partner = self.env['res.partner'].browse(partner_id)
        product = self.env['product.product'].browse(product_id)
        currency = self.env['res.currency'].browse(currency_id)
        partner.check_access('read')
        product.check_access('read')
        currency.check_access('read')
        domain = self._qing_quotation_history_domain(partner, company) + [
            ('product_id', '=', product.id),
            ('currency_id', '=', currency.id),
        ]
        if order_id:
            self.env['sale.order'].browse(order_id).check_access('read')
            domain.append(('order_id', '!=', order_id))

        lines = self.search(domain, order=HISTORY_ORDER, limit=HISTORY_LIMIT + 1)
        unit = product.uom_id
        states = dict(self._fields['state']._description_selection(self.env))
        states['draft'] = self.env._('Draft Quotation')
        digits = self.env['decimal.precision'].precision_get('Product Price')
        return {
            'product': product.display_name,
            'currency': currency.name,
            'unit': unit.display_name,
            'price_digits': max(currency.decimal_places, digits),
            'rows': [line._qing_quotation_history_row(unit, states) for line in lines[:HISTORY_LIMIT]],
            'has_more': len(lines) > HISTORY_LIMIT,
        }

    def action_qing_open_quotation_document(self):
        self.ensure_one()
        self.check_access('read')
        order = self.order_id
        order.check_access('read')
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Source Document'),
            'res_model': 'sale.order',
            'res_id': order.id,
            'views': [(False, 'form')],
            'target': 'current',
        }

    def write(self, vals):
        if vals.get('order_id') and self.env.user._qing_sales_team_domain():
            self.env['sale.order'].browse(vals['order_id']).check_access('write')
        return super().write(vals)
