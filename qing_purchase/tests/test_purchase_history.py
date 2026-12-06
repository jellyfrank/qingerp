from odoo import Command
from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged


@tagged('post_install', '-at_install')
class TestPurchaseHistory(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.vendor = cls.env['res.partner'].create({'name': 'History vendor', 'is_company': True})
        cls.vendor_contact = cls.env['res.partner'].create({
            'name': 'History vendor contact', 'parent_id': cls.vendor.id,
        })
        cls.unit = cls.env.ref('uom.product_uom_unit')
        cls.dozen = cls.env.ref('uom.product_uom_dozen')
        cls.product = cls._create_product(name='History service', type='service', uom_id=cls.unit.id)
        cls.buyer = new_test_user(cls.env, login='purchase_history_buyer',
                                  groups='purchase.group_purchase_user')
        cls.peer = new_test_user(cls.env, login='purchase_history_peer',
                                 groups='purchase.group_purchase_user')
        cls.manager = new_test_user(cls.env, login='purchase_history_manager',
                                    groups='purchase.group_purchase_manager')
        cls.employee = new_test_user(cls.env, login='purchase_history_employee', groups='base.group_user')

    def _order(self, state='draft', buyer=None, product=None, vendor=None, currency=None,
               company=None, date='2026-01-01 10:00:00', line_count=1, **line_vals):
        company = company or self.company
        return self.env['purchase.order'].with_company(company).create({
            'partner_id': (vendor or self.vendor).id,
            'company_id': company.id,
            'currency_id': (currency or company.currency_id).id,
            'user_id': (buyer or self.buyer).id,
            'date_order': date,
            'state': state,
            'order_line': [Command.create({
                'product_id': (product or self.product).id, 'uom_id': self.unit.id,
                'product_qty': 1, 'price_unit': 60, 'tax_ids': [Command.clear()],
                **line_vals,
            }) for _index in range(line_count)],
        })

    def _history(self, user=None, order=None, company=None):
        model = self.env['purchase.order.line'].with_user(user or self.buyer)
        return model.qing_get_purchase_history(
            self.vendor.id, self.product.id, (company or self.company).id,
            self.company.currency_id.id, order.id if order else False,
        )

    def test_scope_and_source_document_permissions(self):
        draft = self._order(vendor=self.vendor_contact)
        sent = self._order(state='sent', date='2026-01-02 10:00:00')
        pending = self._order(state='to approve', date='2026-01-03 10:00:00')
        ordered = self._order(state='purchase', date='2026-01-04 10:00:00')
        current = self._order()
        self._order(state='cancel')
        self._order(vendor=self.partner_a)
        other_product = self._order(product=self._create_product(name='Another history service', type='service'))
        foreign_currency = (self.env.ref('base.EUR') | self.env.ref('base.USD')) - self.company.currency_id
        foreign = self._order(currency=foreign_currency[:1])
        hidden = self._order(buyer=self.peer)
        other_company = self.setup_other_company()['company']
        self.manager.company_ids |= other_company
        self._order(buyer=self.manager, company=other_company)

        def history_orders(history):
            return [row['order_id'] for row in history['rows']]

        self.assertEqual(history_orders(self._history(order=current)), [ordered.id, pending.id, sent.id, draft.id])
        self.assertEqual(set(history_orders(self._history(user=self.manager))),
                         {draft.id, sent.id, pending.id, ordered.id, current.id, hidden.id})
        with self.assertRaises(AccessError):
            self._history(order=hidden)
        with self.assertRaises(AccessError):
            self._history(user=self.employee)
        with self.assertRaises(AccessError):
            self._history(company=other_company)
        with self.assertRaises(AccessError):
            hidden.order_line.with_user(self.buyer).action_qing_open_purchase_document()
        self.assertEqual(draft.order_line.with_user(self.buyer).action_qing_open_purchase_document()['res_id'],
                         draft.id)

        action = self.vendor.with_user(self.buyer).action_qing_purchase_history()
        details = self.env['purchase.order.line'].with_user(self.buyer).search(
            action['domain'], order='date_order desc, id desc',
        )
        self.assertEqual([line.order_id.id for line in details],
                         [ordered.id, pending.id, sent.id, foreign.id, other_product.id, current.id, draft.id])
        with self.assertRaises(AccessError):
            self.vendor.with_user(self.employee).action_qing_purchase_history()

    def test_comparable_price_with_discount_tax_and_purchase_unit(self):
        tax = self.env['account.tax'].create({
            'name': 'Purchase history included VAT',
            'company_id': self.company.id, 'type_tax_use': 'purchase',
            'amount_type': 'percent', 'amount': 20, 'price_include_override': 'tax_included',
        })
        order = self._order(
            uom_id=self.dozen.id, product_qty=2, price_unit=144, discount=50,
            tax_ids=[Command.set(tax.ids)],
        )
        self.assertAlmostEqual(order.order_line.qing_price_reduce_taxexcl, 60)
        row, = self._history()['rows']
        self.assertEqual((row['quantity'], row['price_unit'], row['discount']), (2, 144, 50))
        self.assertAlmostEqual(row['comparable_price'], 5)

    def test_limit_and_current_draft_exclusion(self):
        history = self._order(line_count=51)
        current = self._order(line_count=150)
        result = self._history(order=current)
        self.assertTrue(result['has_more'])
        self.assertEqual([row['id'] for row in result['rows']], list(reversed(history.order_line.ids))[:50])
