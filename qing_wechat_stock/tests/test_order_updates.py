from datetime import timedelta

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged

from odoo.addons.qing_wechat.tests.common import create_account


@tagged('post_install', '-at_install')
class TestOrderUpdates(TransactionCase):
    def test_state_transitions_and_partial_deliveries(self):
        account = create_account(self.env)
        partner = self.env['res.partner'].create({'name': 'WeChat order fixture'})
        follower = self.env['qing.wechat.follower'].create({
            'account_id': account.id, 'openid': 'oOrderFixture', 'partner_id': partner.id, 'subscribed': True,
        })
        self.env['qing.wechat.binding'].create({
            'account_id': account.id, 'partner_id': partner.id, 'follower_id': follower.id, 'state': 'confirmed',
            'expires_at': fields.Datetime.now() + timedelta(minutes=10), 'consented_at': fields.Datetime.now(),
        })
        template = self.env['qing.wechat.template'].create({
            'account_id': account.id, 'remote_uid': 'tmpl-order', 'name': 'Order Update', 'content': '{{character_string1.DATA}}',
        })
        for event in ('confirmed', 'cancelled', 'shipped'):
            self.env['qing.wechat.scenario'].create({
                'account_id': account.id, 'template_id': template.id, 'event': event,
                'active': True, 'field_sources': {'character_string1': 'order'},
            })
        product = self.env['product.product'].create({'name': 'Fixture Product', 'type': 'consu', 'list_price': 12})
        order = self.env['sale.order'].create({
            'partner_id': partner.id, 'order_line': [Command.create({'product_id': product.id, 'product_uom_qty': 2})],
        })
        order.action_confirm()
        order.action_cancel()
        order.action_draft()
        order.action_confirm()
        order._qing_wechat_order_notice('confirmed', order.qing_wechat_transition_id)
        picking = order.picking_ids.filtered(lambda row: row.state not in ('cancel', 'done'))
        picking.picking_type_id.create_backorder = 'always'
        first_move = picking.move_ids
        first_move.quantity = 1
        picking.button_validate()
        backorder = picking.backorder_ids.filtered(lambda row: row.state not in ('cancel', 'done'))
        self.assertEqual(len(backorder), 1)
        backorder.move_ids.quantity = 1
        backorder.button_validate()
        messages = follower.message_ids.sorted('id')
        self.assertEqual([msg._inbound_data()['scenario'] for msg in messages],
                         ['confirmed', 'cancelled', 'confirmed', 'shipped', 'shipped'])
        self.assertEqual(set(messages.mapped('state')), {'queued'})
