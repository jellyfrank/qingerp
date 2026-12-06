from odoo import Command, api, fields, models

from .delivery_tracking import ALERT_STATES, STATES

# From least to most advanced; a transfer with several parcels shows the least advanced one.
PROGRESS = ['pending', 'not_found', 'info_received', 'in_transit', 'pickup', 'out_for_delivery', 'expired', 'delivered']


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    @api.depends('track17_tracking_ids.state', 'track17_tracking_ids.delivered_date', 'track17_tracking_ids.active')
    def _compute_track17_state(self):
        for picking in self:
            trackings = picking.track17_tracking_ids
            states = set(trackings.mapped('state'))
            alert = next((state for state in ALERT_STATES if state in states), False)
            picking.track17_state = alert or (min(states, key=PROGRESS.index) if states else False)
            delivered = picking.track17_state == 'delivered' and trackings.mapped('delivered_date')
            picking.track17_delivered_date = max(delivered) if delivered and all(delivered) else False

    @api.depends('track17_tracking_ids.events', 'track17_tracking_ids.error_message')
    @api.depends_context('tz')
    def _compute_track17_detail(self):
        for picking in self:
            trackings = picking.track17_tracking_ids
            blocks = []
            for tracking in trackings:
                lines = [tracking.name] if len(trackings) > 1 else []
                lines += [text for text in (tracking.error_message, tracking.detail) if text]
                blocks.append('\n'.join(lines))
            picking.track17_detail = '\n\n'.join(block for block in blocks if block)

    def _track17_numbers(self):
        """Return the tracking numbers of the transfer that 17TRACK can follow."""
        self.ensure_one()
        Tracking = self.env['qing.delivery.tracking']
        numbers = []
        for number in (self.carrier_tracking_ref or '').split(','):
            number = number.strip()
            if Tracking._track17_valid_number(number) and number not in numbers:
                numbers.append(number)
        return numbers

    def _track17_link_trackings(self):
        """Keep one tracking record per tracking number of transfers shipped with a tracked method."""
        Tracking = self.env['qing.delivery.tracking'].sudo()
        pending = Tracking
        for picking in self:
            numbers = []
            if picking.carrier_id.track17_enabled and picking.state != 'cancel':
                numbers = picking._track17_numbers()
            previous = picking.sudo().track17_tracking_ids
            trackings = Tracking._track17_ensure(picking.company_id, numbers, picking.carrier_id.track17_carrier_id)
            if trackings == previous:
                continue
            picking.sudo().track17_tracking_ids = [Command.set(trackings.ids)]
            (previous - trackings)._track17_archive_unused()
            pending |= trackings.filtered(lambda tracking: not tracking.last_sync)
        if pending:
            Tracking._track17_trigger_sync()

    track17_delivered_date = fields.Datetime(
        string='Delivered On', compute='_compute_track17_state', store=True, copy=False)
    track17_detail = fields.Text(string='Tracking Route', compute='_compute_track17_detail', compute_sudo=True)
    track17_enabled = fields.Boolean(related='carrier_id.track17_enabled')
    track17_state = fields.Selection(
        STATES, string='Tracking Status', compute='_compute_track17_state', store=True, copy=False)
    track17_tracking_ids = fields.Many2many(
        'qing.delivery.tracking', 'qing_delivery_tracking_picking_rel', 'picking_id', 'tracking_id',
        string='Shipment Trackings', copy=False,
    )

    @api.model_create_multi
    def create(self, vals_list):
        pickings = super().create(vals_list)
        pickings.filtered('carrier_tracking_ref')._track17_link_trackings()
        return pickings

    def write(self, vals):
        result = super().write(vals)
        if 'carrier_tracking_ref' in vals or 'carrier_id' in vals:
            self._track17_link_trackings()
        return result

    def unlink(self):
        trackings = self.sudo().track17_tracking_ids
        result = super().unlink()
        trackings._track17_archive_unused()
        return result

    def action_track17_refresh(self):
        self._track17_link_trackings()
        trackings = self.sudo().track17_tracking_ids
        trackings._track17_refresh()
        return trackings._track17_refresh_notification()

    def action_track17_open(self):
        self.ensure_one()
        trackings = self.track17_tracking_ids
        action = self.env['ir.actions.act_window']._for_xml_id('qing_delivery_17track.action_delivery_tracking')
        if len(trackings) == 1:
            action.update(views=[(False, 'form')], res_id=trackings.id)
        else:
            action['domain'] = [('id', 'in', trackings.ids)]
        return action
