from collections import Counter

from odoo import _, Command, fields, models
from odoo.exceptions import UserError

# Native catalog carts stay pending unless this system parameter is set; B2B ordering uses its own flow.
CART_PARAMETER = 'qing_whatsapp_sale.cart_quotations'


class WhatsappCommerceEvent(models.Model):
    _inherit = 'qing.whatsapp.commerce.event'
    _check_company_auto = True

    def _cart_products(self, order):
        items = order.get('product_items')
        if not isinstance(items, list) or not items:
            raise UserError(_('The cart contains no products.'))

        quantities = Counter()
        for item in items:
            if not isinstance(item, dict):
                raise UserError(_('The cart contains an invalid item.'))
            sku = item.get('product_retailer_id')
            quantity = item.get('quantity')
            if not isinstance(sku, str) or not sku.strip():
                raise UserError(_('A cart item has no product code.'))
            if isinstance(quantity, str) and quantity.isascii() and quantity.isdecimal() and len(quantity) <= 2:
                quantity = int(quantity)
            if type(quantity) is not int or not 1 <= quantity <= 99:
                raise UserError(_('Invalid quantity for product %s.', sku))
            quantities[sku] += quantity
            if quantities[sku] > 99:
                raise UserError(_('The cart exceeds 99 units for product %s.', sku))

        variants = self.env['product.product'].search([
            ('company_id', 'in', [False, self.company_id.id]),
            ('default_code', 'in', list(quantities)),
            ('sale_ok', '=', True),
        ]).grouped('default_code')
        lines = []
        for sku, quantity in quantities.items():
            product = variants.get(sku)
            if not product or len(product) != 1:
                raise UserError(_('Product %s must match one active sellable SKU in this company.', sku))
            lines.append(Command.create({'product_id': product.id, 'product_uom_qty': quantity}))
        return lines

    def _cart_customer(self):
        conversation = self.conversation_id
        if not conversation.number and not conversation.partner_id:
            raise UserError(_('This customer hides their phone number. Link a customer to the conversation first.'))
        number = '+' + conversation.number if conversation.number else False
        if conversation.partner_id:
            partner = conversation.partner_id
            if (not partner.active or (number and partner.phone_sanitized != number)
                    or (partner.company_id and partner.company_id != self.company_id)):
                raise UserError(_('Link an active customer whose phone matches this conversation.'))
            return partner

        Partner = self.env['res.partner']
        partners = Partner.with_context(active_test=False).search([
            ('company_id', 'in', [False, self.company_id.id]),
            ('phone_sanitized', '=', number),
        ], limit=2)
        if len(partners) > 1 or (partners and not partners.active):
            raise UserError(_('Link the correct customer to this conversation before retrying.'))
        # The contact constraint also covers simultaneous carts across different WhatsApp accounts.
        return partners or Partner.create({
            'name': number,
            'phone': number,
            'company_id': self.company_id.id,
            'qing_whatsapp_cart_number': number,
        })

    def _create_cart_quotation(self, salesperson):
        account = self.account_id
        order = self.payload
        if not isinstance(order, dict) or str(order.get('catalog_id')) != account.catalog_uid:
            raise UserError(_('The cart does not belong to the catalog configured for this account.'))

        lines = self._cart_products(order)
        partner = self._cart_customer()
        quotation = self.env['sale.order'].with_user(salesperson).create({
            'company_id': self.company_id.id,
            'partner_id': partner.id,
            'user_id': salesperson.id,
            'qing_conversation_id': self.conversation_id.id,
            'order_line': lines,
        })
        if any(
            item.get('currency') and item['currency'] != quotation.currency_id.name
            for item in order['product_items']
        ):
            raise UserError(_('The cart currency differs from the customer’s quotation currency.'))
        if not self.conversation_id.partner_id:
            self.conversation_id.partner_id = partner
        self.write({'sale_order_id': quotation.id, 'quotation_issue': False})

    def _cart_quotations_enabled(self):
        return self.env['ir.config_parameter'].sudo().get_bool(CART_PARAMETER)

    def _handle_order(self):
        self.ensure_one()
        if self.sale_order_id:
            return True
        if not self._cart_quotations_enabled():
            return super()._handle_order()
        account = self.account_id
        salesperson = account.cart_salesperson_id
        if not salesperson:
            return super()._handle_order()
        if not account.active or not account._eligible_cart_salesperson(salesperson):
            self.quotation_issue = _('The account needs an active cart quotation salesperson.')
            return False

        owner = self.conversation_id.owner_id
        if owner and account._eligible_cart_salesperson(owner):
            salesperson = owner
        company = self.company_id
        event = self.with_company(company).with_context(allowed_company_ids=company.ids)
        try:
            with self.env.cr.savepoint():
                event._create_cart_quotation(salesperson)
        except UserError as exc:
            self.quotation_issue = str(exc)
            return False
        return True

    quotation_issue = fields.Char(readonly=True, copy=False)
    sale_order_id = fields.Many2one('sale.order', readonly=True, copy=False, check_company=True)

    def action_retry_cart_quotation(self):
        self.ensure_one()
        self.check_access('read')
        self.conversation_id._check_sender()
        self.env['sale.order'].check_access('create')
        event = self.sudo()
        if not event.try_lock_for_update(allow_referencing=True):
            raise UserError(_('This cart is already being processed. Try again shortly.'))
        event.invalidate_recordset(['state', 'sale_order_id'])
        if event.kind != 'order' or event.state != 'pending':
            raise UserError(_('Only pending WhatsApp carts can be retried.'))
        if not event._cart_quotations_enabled():
            raise UserError(_('Quotations from WhatsApp carts are turned off.'))
        if not event.account_id.cart_salesperson_id:
            raise UserError(_('Assign a cart quotation salesperson on the WhatsApp account first.'))
        event._dispatch_verified_event()
        return True
