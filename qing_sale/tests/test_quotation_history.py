from odoo import Command
from odoo.exceptions import AccessError
from odoo.tools.safe_eval import safe_eval
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install')
class TestQuotationHistory(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.currency = cls.company.currency_id
        cls.partner = cls.env['res.partner'].create({'name': 'Quotation history customer', 'is_company': True})
        cls.contact = cls.env['res.partner'].create({'name': 'Purchaser', 'parent_id': cls.partner.id})
        cls.other_partner = cls.env['res.partner'].create({'name': 'Other quotation customer'})
        cls.unit = cls.env.ref('uom.product_uom_unit')
        cls.pack = cls.env['uom.uom'].create({
            'name': 'Test pack of six', 'relative_uom_id': cls.unit.id, 'relative_factor': 6,
        })
        cls.product = cls.env['product.product'].create({'name': 'Quotation history product', 'uom_id': cls.unit.id})
        cls.other_product = cls.env['product.product'].create({'name': 'Other quotation product'})
        group = 'sales_team.group_sale_salesman_all_leads,qing_sale.group_sale_team_restricted'
        cls.user = new_test_user(cls.env, login='quotation_history_salesperson', groups=group)
        cls.other_user = new_test_user(cls.env, login='quotation_history_other_team', groups=group)
        cls.team = cls.env['crm.team'].create({
            'name': 'Quotation history team', 'member_ids': [Command.link(cls.user.id)],
        })
        cls.other_team = cls.env['crm.team'].create({
            'name': 'Quotation history hidden team', 'member_ids': [Command.link(cls.other_user.id)],
        })

    def _order(self, *, date='2026-01-01 10:00:00', partner=None, state='sent',
               product=None, quantity=1, unit=None, price=120, discount=0, team=None, company=None,
               pricelist=None):
        team = team or self.team
        order_values = {
            'partner_id': (partner or self.partner).id,
            'date_order': date,
            'state': state,
            'team_id': team.id,
            'user_id': team.member_ids[:1].id,
            'company_id': (company or self.company).id,
            'order_line': [Command.create({
                'product_id': (product or self.product).id,
                'product_uom_qty': quantity,
                'product_uom_id': (unit or self.unit).id,
                'price_unit': price,
                'discount': discount,
                'tax_ids': [Command.clear()],
            })],
        }
        if pricelist:
            order_values['pricelist_id'] = pricelist.id
        return self.env['sale.order'].create(order_values)

    def _history(self, order=None):
        lines = self.env['sale.order.line'].with_user(self.user)
        return lines.qing_get_quotation_history(
            self.partner.id, self.product.id, self.company.id, self.currency.id, (order or self.env['sale.order']).id,
        )

    def test_history_uses_document_date_and_preserves_discount_and_unit(self):
        sent = self._order(partner=self.contact, unit=self.pack, quantity=2, discount=25, date='2026-01-02 10:00:00')
        confirmed = self._order(state='sale', price=10)
        current = self._order(date='2026-01-04 10:00:00')
        self._order(partner=self.other_partner)
        self._order(product=self.other_product)
        draft = self._order(state='draft', price=25, date='2026-01-03 10:00:00')
        self._order(state='cancel')
        self._order(team=self.other_team)
        currencies = self.env['res.currency'].with_context(active_test=False)
        foreign_currency = currencies.search([('id', '!=', self.currency.id)], limit=1)
        self.assertTrue(foreign_currency)
        pricelist = self.env['product.pricelist'].create({
            'name': 'Quotation history foreign currency', 'currency_id': foreign_currency.id,
        })
        self._order(pricelist=pricelist)
        data = self._history(current)
        self.assertEqual([row['order_id'] for row in data['rows']], [draft.id, sent.id, confirmed.id])
        self.assertEqual(data['rows'][0]['status'], 'Draft Quotation')
        self.assertEqual(data['rows'][0]['comparable_price'], 25)
        row = data['rows'][1]
        self.assertEqual(row['date'], '2026-01-02 10:00:00')
        self.assertEqual(row['discount'], 25)
        self.assertEqual(row['quantity'], 2)
        self.assertEqual(row['price_unit'], 120)
        self.assertAlmostEqual(row['comparable_price'], 15)

    def test_customer_details_respect_current_company_and_team(self):
        sent = self._order(partner=self.contact)
        draft = self._order(state='draft')
        self._order(state='cancel')
        self._order(team=self.other_team)
        other_company = self.env['res.company'].create({'name': 'Quotation history other company'})
        other_team = self.env['crm.team'].create({'name': 'Other company', 'company_id': other_company.id})
        self._order(company=other_company, team=other_team)
        lines = self.env['sale.order.line'].with_user(self.user)
        action = self.partner.with_user(self.user).action_qing_quotation_details()
        self.assertFalse(safe_eval(action['context']))
        self.assertEqual(set(lines.search(action['domain']).order_id.ids), {sent.id, draft.id})
        self.assertEqual(sent.order_line.with_user(self.user).action_qing_open_quotation_document()['res_id'], sent.id)
        with self.assertRaises(AccessError):
            lines.qing_get_quotation_history(self.partner.id, self.product.id, other_company.id, self.currency.id)

    def test_saved_unsent_quotation_is_history_even_when_no_quotation_has_been_sent(self):
        draft = self._order(state='draft', price=42)
        current = self._order(state='draft', price=99, date='2026-01-02 10:00:00')
        self._order(state='cancel', price=100)
        rows = self._history(current)['rows']
        self.assertEqual([(r['order_id'], r['comparable_price']) for r in rows], [(draft.id, 42)])

    def test_incomparable_prices_stay_in_details_and_zero_price_stays_in_trend(self):
        zero_qty = self._order(quantity=0)
        unrelated_unit = self.env['uom.uom'].create({'name': 'Test unrelated unit'})
        unrelated = self._order(unit=unrelated_unit)
        free = self._order(price=0)
        rows = {row['order_id']: row for row in self._history()['rows']}
        self.assertIsNone(rows[zero_qty.id]['comparable_price'])
        self.assertIsNone(rows[unrelated.id]['comparable_price'])
        self.assertEqual(rows[free.id]['comparable_price'], 0)
