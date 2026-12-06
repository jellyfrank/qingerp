from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.fields import Domain


HISTORY_ORDER = 'date_order desc, id desc'
HISTORY_LIMIT = 50
HISTORY_STATES = ('draft', 'sent', 'to approve', 'purchase')


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    @api.depends('price_subtotal', 'product_qty')
    def _compute_qing_price_reduce_taxexcl(self):
        for line in self:
            line.qing_price_reduce_taxexcl = (
                line.price_subtotal / line.product_qty if line.product_qty else 0.0
            )

    @api.model
    def _qing_purchase_history_domain(self, partner, company):
        if not self.env.user.has_group('purchase.group_purchase_user') or company not in self.env.companies:
            raise AccessError(self.env._('You cannot view purchase history for this company.'))
        return Domain([
            ('partner_id', 'child_of', partner.id),
            ('company_id', '=', company.id),
            ('state', 'in', HISTORY_STATES),
            ('display_type', '=', False),
            ('is_downpayment', '=', False),
            ('product_id', '!=', False),
            ('order_id', 'access', 'read'),
        ])

    def _qing_purchase_history_row(self, reference_unit, states):
        self.ensure_one()
        unit = self.uom_id
        comparable_price = None
        if self.product_qty > 0 and unit and reference_unit and unit._has_common_reference(reference_unit):
            comparable_price = unit._compute_price(self.qing_price_reduce_taxexcl, reference_unit)
        return {
            'id': self.id,
            'order_id': self.order_id.id,
            'document': self.order_id.name,
            'date': fields.Datetime.to_string(self.date_order),
            'status': states[self.state],
            'quantity': self.product_qty,
            'unit': unit.display_name or '',
            'price_unit': self.price_unit,
            'discount': self.discount,
            'comparable_price': comparable_price,
        }

    qing_price_reduce_taxexcl = fields.Float(
        string='Discounted Untaxed Unit Price',
        compute='_compute_qing_price_reduce_taxexcl',
        digits='Product Price',
    )

    @api.model
    def qing_get_purchase_history(self, partner_id, product_id, company_id, currency_id, order_id=False):
        """Read matching vendor prices, including from an unsaved RFQ."""
        company = self.env['res.company'].browse(company_id)
        partner = self.env['res.partner'].browse(partner_id)
        product = self.env['product.product'].browse(product_id)
        currency = self.env['res.currency'].browse(currency_id)
        domain = self._qing_purchase_history_domain(partner, company)
        partner.check_access('read')
        product.check_access('read')
        currency.check_access('read')
        domain &= Domain('product_id', '=', product.id) & Domain('currency_id', '=', currency.id)
        if order_id:
            self.env['purchase.order'].browse(order_id).check_access('read')
            domain &= Domain('order_id', '!=', order_id)

        lines = self.search(domain, order=HISTORY_ORDER, limit=HISTORY_LIMIT + 1)
        unit = product.uom_id
        states = dict(self._fields['state']._description_selection(self.env))
        states['draft'] = self.env._('Draft RFQ')
        digits = self.env['decimal.precision'].precision_get('Product Price')
        return {
            'product': product.display_name,
            'currency': currency.name,
            'unit': unit.display_name,
            'price_digits': max(currency.decimal_places, digits),
            'rows': [line._qing_purchase_history_row(unit, states) for line in lines[:HISTORY_LIMIT]],
            'has_more': len(lines) > HISTORY_LIMIT,
        }

    def action_qing_open_purchase_document(self):
        self.ensure_one()
        self.check_access('read')
        order = self.order_id
        order.check_access('read')
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Source Purchase Document'),
            'res_model': 'purchase.order',
            'res_id': order.id,
            'views': [(False, 'form')],
            'target': 'current',
        }

    def write(self, vals):
        if not self.env.su and vals.get('order_id') and self.env.user._qing_purchase_restricted():
            self.env['purchase.order'].browse(vals['order_id']).check_access('write')
        return super().write(vals)
