import logging
import re
from collections import defaultdict
from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import split_every

from ..services import client as track17
from ..services.client import Track17Client, Track17Error

_logger = logging.getLogger(__name__)

ALERT_STATES = ('exception', 'delivery_failure')
CRON_LIMIT = 400
ERROR_LENGTH = 500
FINAL_STATES = ('delivered', 'expired')
MAX_AGE_DAYS = 180
NOTIFY_GROUP_PARAMETER = 'qing_delivery_17track.notify_group_id'
NOTIFY_LIMIT = 200
NUMBER_PATTERN = re.compile(r'[A-Za-z0-9-]{5,50}\Z')
REFRESH_HOURS = 24
TOKEN_PARAMETER = 'qing_delivery_17track.token'

STATES = [
    ('pending', 'Waiting for Updates'),
    ('not_found', 'Not Found'),
    ('info_received', 'Information Received'),
    ('in_transit', 'In Transit'),
    ('pickup', 'Ready for Pickup'),
    ('out_for_delivery', 'Out for Delivery'),
    ('delivery_failure', 'Delivery Failed'),
    ('delivered', 'Delivered'),
    ('exception', 'Exception'),
    ('expired', 'Expired'),
]
STATE_BY_STATUS = {
    'NotFound': 'not_found',
    'InfoReceived': 'info_received',
    'InTransit': 'in_transit',
    'AvailableForPickup': 'pickup',
    'OutForDelivery': 'out_for_delivery',
    'DeliveryFailure': 'delivery_failure',
    'Delivered': 'delivered',
    'Exception': 'exception',
    'Expired': 'expired',
}
# 17TRACK sub-status -> (selection key, label)
SUB_STATUSES = {
    'NotFound_Other': ('not_found_other', 'No Information Yet'),
    'NotFound_InvalidCode': ('not_found_invalid_code', 'Invalid Tracking Number'),
    'InfoReceived': ('info_received', 'Carrier Informed'),
    'InTransit_PickedUp': ('in_transit_picked_up', 'Picked Up'),
    'InTransit_Other': ('in_transit_other', 'On the Way'),
    'InTransit_Departure': ('in_transit_departure', 'Departed'),
    'InTransit_Arrival': ('in_transit_arrival', 'Arrived'),
    'InTransit_CustomsProcessing': ('in_transit_customs_processing', 'Customs Processing'),
    'InTransit_CustomsReleased': ('in_transit_customs_released', 'Customs Released'),
    'InTransit_CustomsRequiringInformation': ('in_transit_customs_information', 'Customs Requires Information'),
    'Expired_Other': ('expired_other', 'No Update for a Long Time'),
    'AvailableForPickup_Other': ('pickup_other', 'Waiting for Collection'),
    'OutForDelivery_Other': ('out_for_delivery_other', 'With the Courier'),
    'DeliveryFailure_Other': ('delivery_failure_other', 'Delivery Attempt Failed'),
    'DeliveryFailure_NoBody': ('delivery_failure_nobody', 'Nobody at the Address'),
    'DeliveryFailure_Security': ('delivery_failure_security', 'Held for Security or Customs'),
    'DeliveryFailure_Rejected': ('delivery_failure_rejected', 'Refused by the Recipient'),
    'DeliveryFailure_InvalidAddress': ('delivery_failure_address', 'Incorrect Address'),
    'Delivered_Other': ('delivered_other', 'Handed Over'),
    'Exception_Other': ('exception_other', 'Unusual Event'),
    'Exception_Returning': ('exception_returning', 'Returning to Sender'),
    'Exception_Returned': ('exception_returned', 'Returned to Sender'),
    'Exception_NoBody': ('exception_nobody', 'Recipient Not Found'),
    'Exception_Security': ('exception_security', 'Security or Customs Issue'),
    'Exception_Damage': ('exception_damage', 'Damaged'),
    'Exception_Rejected': ('exception_rejected', 'Refused'),
    'Exception_Delayed': ('exception_delayed', 'Delayed'),
    'Exception_Lost': ('exception_lost', 'Lost'),
    'Exception_Destroyed': ('exception_destroyed', 'Destroyed'),
    'Exception_Cancel': ('exception_cancel', 'Cancelled'),
}
SUB_STATES = list(SUB_STATUSES.values())
RESET_VALUES = {
    'delivered_date': False,
    'error_date': False,
    'error_message': False,
    'error_notified': False,
    'events': False,
    'last_sync': False,
    'latest_event': False,
    'latest_event_date': False,
    'latest_location': False,
    'picked_up_date': False,
    'registered': False,
    'state': 'pending',
    'stopped': False,
    'sub_state': False,
}


class DeliveryTracking(models.Model):
    _name = 'qing.delivery.tracking'
    _description = 'Shipment Tracking'
    _order = 'id desc'
    _check_company_auto = True

    @api.constrains('name')
    def _check_name(self):
        for tracking in self:
            if not self._track17_valid_number(tracking.name):
                raise ValidationError(self.env._(
                    'A tracking number has 5 to 50 letters, digits or hyphens: %s', tracking.name))

    @api.depends('events')
    @api.depends_context('tz')
    def _compute_detail(self):
        Picking = self.env['stock.picking']
        for tracking in self:
            events = []
            for event in tracking.events or []:
                moment = event.get('time_text') or ''
                if event.get('time'):
                    local = fields.Datetime.context_timestamp(tracking, fields.Datetime.to_datetime(event['time']))
                    moment = local.strftime('%Y-%m-%d %H:%M')
                events.append({
                    'time': moment, 'description': event.get('description'), 'location': event.get('location'),
                })
            tracking.detail = Picking._qing_format_tracking_events(events)

    @api.depends('name')
    def _compute_tracking_url(self):
        for tracking in self:
            tracking.tracking_url = track17.TRACKING_PAGE_URL % tracking.name if tracking.name else False

    @api.model
    def _track17_token(self):
        return self.env['ir.config_parameter'].sudo().get_str(TOKEN_PARAMETER).strip()

    @api.model
    def _track17_client(self):
        token = self._track17_token()
        if not token:
            raise UserError(self.env._('Enter the 17TRACK API key in the Inventory settings first.'))
        return Track17Client(token)

    @api.model
    def _track17_valid_number(self, number):
        return bool(number and NUMBER_PATTERN.match(number))

    @api.model
    def _track17_trigger_sync(self):
        cron = self.env.ref('qing_delivery_17track.ir_cron_track17_sync', raise_if_not_found=False)
        if cron and self._track17_token():
            cron.sudo()._trigger()

    @api.model
    def _track17_ensure(self, company, numbers, carrier):
        """Return one tracking record per number of a company, creating or restoring them."""
        if not numbers:
            return self.browse()
        domain = [('company_id', '=', company.id), ('name', 'in', numbers)]
        existing = {tracking.name: tracking for tracking in self.with_context(active_test=False).search(domain)}
        trackings = self.browse()
        for number in numbers:
            tracking = existing.get(number)
            if not tracking:
                tracking = self.create({
                    'name': number, 'company_id': company.id, 'carrier_id': carrier.id, 'manual': False,
                })
            elif not tracking.active:
                tracking.active = True
            trackings |= tracking
        return trackings

    def _track17_archive_unused(self):
        """Stop following numbers that were created from a transfer and left it."""
        for tracking in self:
            if not tracking.manual and not tracking.picking_ids:
                tracking.active = False

    def _track17_recipient(self):
        self.ensure_one()
        return self.partner_id or self.picking_ids[:1].partner_id

    def _track17_parameter_value(self, name):
        """Return the value of an additional carrier parameter from the recipient or shipment."""
        self.ensure_one()
        partner = self._track17_recipient()
        commercial = partner.commercial_partner_id
        if name == 'cpf_or_cnpj':
            return re.sub(r'[^0-9A-Za-z]', '', partner.vat or commercial.vat or '')
        if name == 'destination_country':
            return partner.country_id.code or ''
        if name == 'postal_code':
            return (partner.zip or '').strip()
        if name in ('phone_number', 'phone_number_last_4'):
            digits = re.sub(r'\D', '', partner.phone or commercial.phone or '')
            if name == 'phone_number_last_4':
                return digits[-4:]
            return digits or (partner.email or commercial.email or '').strip()
        if name == 'ship_date':
            picking = self.picking_ids[:1]
            moment = self.ship_date or picking.date_done or picking.scheduled_date or self.create_date
            return moment.strftime('%Y/%m/%d') if moment else ''
        return ''

    def _track17_register_values(self):
        """Return the register payload of a number and the required details that are missing."""
        self.ensure_one()
        code = self.carrier_id.code
        payload = {'number': self.name, 'tag': str(self.id)}
        if code:
            payload['carrier'] = int(code)
        missing = []
        for parameter in track17.additional_parameters(code):
            name = parameter['parameter']
            field = track17.PARAMETER_FIELDS.get(name)
            value = field and self._track17_parameter_value(name)
            if value:
                payload[field] = value
            elif parameter['required']:
                missing.append(name)
        return payload, missing

    def _track17_by_number(self):
        groups = defaultdict(self.browse)
        for tracking in self:
            groups[tracking.name] |= tracking
        return groups

    def _track17_fail(self, message):
        """Keep the reason of a failed synchronization; the first failure date starts the alert."""
        now = fields.Datetime.now()
        message = str(message)[:ERROR_LENGTH]
        for tracking in self:
            vals = {'error_message': message, 'last_sync': now}
            if not tracking.error_date:
                vals['error_date'] = now
            tracking.write(vals)

    def _track17_synced(self):
        """17TRACK follows the number and has nothing new."""
        self.write({
            'error_date': False, 'error_message': False, 'error_notified': False,
            'last_sync': fields.Datetime.now(),
        })

    def _track17_set_carrier(self, code):
        """Adopt the carrier 17TRACK detected or corrected."""
        if not code:
            return
        carrier = self.env['qing.delivery.tracking.carrier']._track17_from_code(code)
        for tracking in self.filtered(lambda item: item.carrier_id != carrier):
            previous = tracking.carrier_id
            # ``registered`` in the values keeps write() from registering the number again.
            tracking.write({'carrier_id': carrier.id, 'registered': tracking.registered})
            if previous:
                body = self.env._(
                    '17TRACK follows %(number)s with carrier %(new)s instead of %(old)s.',
                    number=tracking.name, new=carrier.display_name, old=previous.display_name,
                )
                for picking in tracking.picking_ids:
                    picking.message_post(body=body)

    def _track17_register(self):
        """Register the numbers with 17TRACK. Registering consumes quota once per number."""
        client = self._track17_client()
        for chunk in split_every(track17.BATCH_LIMIT, self.ids, self.browse):
            payloads = {}
            sent = self.browse()
            for tracking in chunk:
                payload, missing = tracking._track17_register_values()
                if missing:
                    tracking._track17_fail(self.env._(
                        '17TRACK needs these details for this carrier: %s. '
                        'Complete the recipient or choose another carrier.', ', '.join(missing)))
                    continue
                payloads.setdefault(tracking.name, payload)
                sent |= tracking
            if not payloads:
                continue
            try:
                accepted, rejected = client.register(list(payloads.values()))
            except Track17Error as error:
                sent._track17_fail(error)
                continue
            by_number = sent._track17_by_number()
            for item in accepted:
                trackings = by_number.get(item.get('number'), self.browse())
                trackings.write({'registered': True, 'stopped': False})
                trackings._track17_set_carrier(item.get('carrier'))
            for item in rejected:
                trackings = by_number.get(item.get('number'), self.browse())
                error = item.get('error') or {}
                if error.get('code') == track17.ERROR_ALREADY_REGISTERED:
                    trackings.write({'registered': True})
                else:
                    trackings._track17_fail(error.get('message') or error.get('code'))

    def _track17_load(self):
        """Read the tracking information; return the records 17TRACK does not follow yet."""
        client = self._track17_client()
        unknown = self.browse()
        for chunk in split_every(track17.BATCH_LIMIT, self.ids, self.browse):
            by_number = chunk._track17_by_number()
            payloads = []
            for number, trackings in by_number.items():
                payload = {'number': number}
                if trackings[0].carrier_id.code:
                    payload['carrier'] = int(trackings[0].carrier_id.code)
                payloads.append(payload)
            try:
                accepted, rejected = client.get_track_info(payloads)
            except Track17Error as error:
                chunk._track17_fail(error)
                continue
            for item in accepted:
                trackings = by_number.get(item.get('number'), self.browse())
                info = track17.parse_track_info(item)
                if info:
                    trackings._track17_apply(info)
                else:
                    trackings._track17_synced()
            for item in rejected:
                trackings = by_number.get(item.get('number'), self.browse())
                error = item.get('error') or {}
                if error.get('code') == track17.ERROR_NOT_REGISTERED:
                    unknown |= trackings
                elif error.get('code') == track17.ERROR_NO_TRACKING_INFO:
                    trackings._track17_synced()
                else:
                    trackings._track17_fail(error.get('message') or error.get('code'))
        return unknown

    def _track17_apply(self, info):
        """Store the status, milestones and route sent by 17TRACK."""
        state = STATE_BY_STATUS.get(info['status'])
        latest = info['latest'] or (info['events'][0] if info['events'] else {})
        delivered = info['delivered']
        if state == 'delivered' and not delivered:
            delivered = latest.get('time')
        vals = {
            'delivered_date': delivered or False,
            'error_date': False,
            'error_message': False,
            'error_notified': False,
            'events': info['events'],
            'last_sync': fields.Datetime.now(),
            'latest_event': latest.get('description') or False,
            'latest_event_date': latest.get('time') or False,
            'latest_location': latest.get('location') or False,
            'picked_up_date': info['picked_up'] or False,
            'sub_state': SUB_STATUSES.get(info['sub_status'], (False,))[0],
        }
        if state:
            vals['state'] = state
        self.write(vals)
        self._track17_set_carrier(info['carrier'])

    def _track17_refresh(self):
        """Register what 17TRACK does not follow yet, then read the tracking information."""
        # Every outcome below stamps the synchronization time again.
        self.write({'last_sync': False})
        self.filtered(lambda tracking: not tracking.registered)._track17_register()
        unknown = self.filtered('registered')._track17_load()
        if unknown:
            unknown.write({'registered': False})
            unknown._track17_register()
            unknown.filtered('registered')._track17_load()
        # A number 17TRACK left out of its answer must not keep the scheduler looping on it.
        silent = self.filtered(lambda tracking: not tracking.last_sync)
        silent._track17_fail(self.env._('17TRACK returned no result for this number.'))
        return True

    def _track17_refresh_notification(self):
        if not self:
            return self._qing_notify(
                self.env._('There is no valid tracking number to follow.'), notification_type='warning')
        failed = self.filtered('error_message')
        if not failed:
            return self._qing_notify(self.env._('Tracking updated.'), notification_type='success', reload=True)
        message = '\n'.join(f'{tracking.name}: {tracking.error_message}' for tracking in failed)
        return self._qing_notify(message, notification_type='warning', sticky=True, reload=True)

    @api.model
    def _track17_notify_failures(self):
        """Tell the notification group once about each number that stopped synchronizing."""
        failed = self.sudo().search(
            [('error_message', '!=', False), ('error_notified', '=', False)], limit=NOTIFY_LIMIT)
        if not failed:
            return
        failed.write({'error_notified': True})
        group_id = self.env['ir.config_parameter'].sudo().get_int(NOTIFY_GROUP_PARAMETER)
        users = self.env['res.groups'].sudo().browse(group_id).exists().all_user_ids
        for company, trackings in failed.grouped('company_id').items():
            partners = users.filtered(lambda user: company in user.company_ids).partner_id
            if not partners:
                continue
            # The scheduler runs as the system user: write in the language of the company.
            env = self.with_context(lang=company.partner_id.lang).env
            rows = Markup().join(
                Markup('<li>%s: %s</li>') % (tracking.name, tracking.error_message) for tracking in trackings)
            body = Markup('<p>%s</p><ul>%s</ul>') % (
                env._('17TRACK could not update these tracking numbers of %s:', company.display_name), rows)
            env['mail.thread'].sudo().message_notify(
                partner_ids=partners.ids, body=body,
                subject=env._('Shipment tracking needs attention'),
            )

    @api.model
    def _track17_webhook(self, event, data):
        """Apply a verified 17TRACK push notification."""
        number = (data or {}).get('number')
        if not number:
            return False
        trackings = self.sudo().with_context(active_test=False).search([('name', '=', number)])
        code = str(data.get('carrier') or '')
        trackings = trackings.filtered(lambda item: item.carrier_id.code in (code, False)) or trackings
        if not trackings:
            return False
        if event == 'TRACKING_STOPPED':
            trackings.write({'stopped': True})
            return True
        info = event == 'TRACKING_UPDATED' and track17.parse_track_info(data)
        if not info:
            return False
        trackings.write({'registered': True, 'stopped': False})
        trackings._track17_apply(info)
        return True

    @api.model
    def _cron_track17_sync(self, limit=CRON_LIMIT):
        """Register new numbers and refresh the ones still on their way."""
        if not self._track17_token():
            return
        now = fields.Datetime.now()
        domain = [
            ('stopped', '=', False),
            ('state', 'not in', FINAL_STATES),
            ('create_date', '>=', now - timedelta(days=MAX_AGE_DAYS)),
            '|', ('last_sync', '=', False), ('last_sync', '<', now - timedelta(hours=REFRESH_HOURS)),
        ]
        Tracking = self.sudo()
        due = Tracking.search(domain, order='last_sync asc nulls first, id', limit=limit)
        remaining = len(due)
        cron = self.env['ir.cron']
        time_left = True
        for company, trackings in due.grouped('company_id').items():
            # Stored error messages are read by the users of the company, not by the system user.
            trackings = trackings.with_context(lang=company.partner_id.lang)
            for chunk in split_every(track17.BATCH_LIMIT, trackings.ids, trackings.browse):
                chunk._track17_refresh()
                remaining -= len(chunk)
                time_left = cron._commit_progress(len(chunk), remaining=remaining)
                if not time_left:
                    break
            if not time_left:
                break
        self._track17_notify_failures()
        if Tracking.search_count(domain, limit=1):
            self._track17_trigger_sync()

    active = fields.Boolean(default=True)
    carrier_id = fields.Many2one(
        'qing.delivery.tracking.carrier', string='Carrier', ondelete='restrict', index='btree_not_null',
        help='Leave empty to let 17TRACK detect the carrier from the number.',
    )
    company_id = fields.Many2one(
        'res.company', required=True, index=True, default=lambda self: self.env.company)
    delivered_date = fields.Datetime(string='Delivered On', readonly=True, copy=False)
    detail = fields.Text(string='Route', compute='_compute_detail')
    error_date = fields.Datetime(string='Failing Since', readonly=True, copy=False)
    error_message = fields.Char(string='Synchronization Error', readonly=True, copy=False)
    error_notified = fields.Boolean(readonly=True, copy=False)
    events = fields.Json(readonly=True, copy=False)
    last_sync = fields.Datetime(string='Last Synchronization', readonly=True, copy=False, index=True)
    latest_event = fields.Char(readonly=True, copy=False)
    latest_event_date = fields.Datetime(string='Latest Event On', readonly=True, copy=False)
    latest_location = fields.Char(readonly=True, copy=False)
    manual = fields.Boolean(
        string='Entered Manually', default=True, readonly=True, copy=False,
        help='Numbers entered here stay active when no transfer uses them.',
    )
    name = fields.Char(string='Tracking Number', required=True, index=True, copy=False)
    partner_id = fields.Many2one(
        'res.partner', string='Recipient', check_company=True,
        help='Some carriers need the postal code, phone number or country of the recipient. '
             'Empty: the delivery address of the transfer.',
    )
    picked_up_date = fields.Datetime(string='Picked Up On', readonly=True, copy=False)
    picking_ids = fields.Many2many(
        'stock.picking', 'qing_delivery_tracking_picking_rel', 'tracking_id', 'picking_id',
        string='Transfers', readonly=True, copy=False,
    )
    registered = fields.Boolean(string='Followed by 17TRACK', readonly=True, copy=False)
    ship_date = fields.Date()
    state = fields.Selection(STATES, string='Status', default='pending', required=True, readonly=True, copy=False, index=True)
    stopped = fields.Boolean(string='Tracking Stopped', readonly=True, copy=False)
    sub_state = fields.Selection(SUB_STATES, string='Detailed Status', readonly=True, copy=False)
    tracking_url = fields.Char(compute='_compute_tracking_url')

    _number_unique = models.Constraint(
        'UNIQUE(company_id, name)', 'This tracking number is already followed in this company.')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name'):
                vals['name'] = vals['name'].strip()
        trackings = super().create(vals_list)
        self._track17_trigger_sync()
        return trackings

    def write(self, vals):
        if 'name' in vals:
            vals = {**RESET_VALUES, **vals, 'name': (vals['name'] or '').strip()}
        elif 'carrier_id' in vals and 'registered' not in vals:
            # A corrected carrier is registered again under its own code.
            vals = dict(vals, registered=False, last_sync=False)
        return super().write(vals)

    def action_track17_refresh(self):
        self._track17_refresh()
        return self._track17_refresh_notification()

    def action_track17_open(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.tracking_url, 'target': 'new'}

    def action_track17_remove(self):
        """Delete the numbers from the 17TRACK account and archive them here."""
        if not (self.env.su or self.env.user.has_group('stock.group_stock_manager')):
            raise AccessError(self.env._('Only inventory administrators can stop following a tracking number.'))
        client = self._track17_client()
        for chunk in split_every(track17.BATCH_LIMIT, self.filtered('registered').ids, self.browse):
            try:
                client.delete([{'number': number} for number in chunk._track17_by_number()])
            except Track17Error as error:
                raise UserError(self.env._('17TRACK could not remove the numbers: %s', error)) from None
        self.write({'registered': False, 'stopped': True, 'active': False})
        return True
