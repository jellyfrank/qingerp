import logging
import mimetypes
import json
from datetime import datetime, timedelta, timezone

from odoo import api, fields, models

from odoo.tools.mimetypes import guess_mimetype

from ..services import messaging
from ..services.official_api import WechatError

from odoo.addons.qing_base.tools.channel_queue import locked_job_environment, snapshot_digest

DIRECTIONS = [
    ('in', 'Received'),
    ('out', 'Sent'),
]
MESSAGE_TYPES = [
    ('text', 'Text'),
    ('image', 'Image'),
    ('voice', 'Voice'),
    ('video', 'Video'),
    ('shortvideo', 'Short video'),
    ('location', 'Location'),
    ('link', 'Link'),
    ('event', 'Event'),
    ('template', 'Template message'),
    ('other', 'Other'),
]
KNOWN_TYPES = frozenset(code for code, _label in MESSAGE_TYPES)
STATES = [
    ('done', 'Done'),
    ('queued', 'Queued'),
    ('sending', 'Sending'),
    ('accepted', 'Accepted'),
    ('delivered', 'Delivered'),
    ('refused', 'Refused'),
    ('retry', 'Waiting to retry'),
    ('unknown', 'Outcome unknown'),
    ('cancelled', 'Cancelled'),
    ('failed', 'Failed'),
]
MAX_CONTENT_LENGTH = 4000
SYSTEM_EVENTS = frozenset({'templatesendjobfinish', 'masssendjobfinish', 'publishjobfinish'})


def _timestamp(value):
    try:
        return datetime.fromtimestamp(int(value), timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError, OverflowError):
        return fields.Datetime.now()


_logger = logging.getLogger(__name__)

MEDIA_MESSAGES = ('image', 'voice', 'video', 'shortvideo')
MEDIA_STATES = [
    ('pending', 'Downloading'),
    ('done', 'Downloaded'),
    ('failed', 'Not available'),
]
MAX_MEDIA_TRIES = 5
# 40007: invalid media ID; WeChat keeps follower media for three days only.
EXPIRED_MEDIA = '40007'
DEFAULT_EXTENSIONS = {'image': 'jpg', 'voice': 'amr', 'video': 'mp4', 'shortvideo': 'mp4'}


class WechatMessage(models.Model):
    @api.model
    def _has_queued_pro_dispatch(self):
        return False

    @api.model
    def _legacy_pro_dispatch(self):
        # The SaaS worker updates one repository at a time.
        return 'qing.wechat.broadcast' in self.env and not self._has_queued_pro_dispatch()

    @api.model
    def _cron_fetch_community_media(self):
        if not self._legacy_pro_dispatch():
            self._cron_fetch_media()

    @api.model
    def _cron_fetch_media(self, limit=20):
        """Download the images, voice and videos followers sent, one locked job each."""
        pending = self.sudo().search([('media_state', '=', 'pending')], limit=limit, order='id')
        for message in pending:
            with locked_job_environment(self.env.registry, f'qing-wechat-media:{message.id}') as env:
                if env is not None:
                    env[self._name].browse(message.id)._fetch_media()
                    env.cr.commit()

    def _fetch_media(self):
        """Store one follower media as a chat attachment, then post it to the chat."""
        self.ensure_one()
        if self.media_state != 'pending':
            return
        channel = self.follower_id._ensure_discuss_channel()
        try:
            with self.env.cr.savepoint():
                raw = messaging.download_temporary(self.account_id._api(), self.media_uid)
                mimetype = guess_mimetype(raw)
                extension = mimetypes.guess_extension(mimetype) if mimetype != 'application/octet-stream' else None
                extension = (extension or '.' + DEFAULT_EXTENSIONS[self.msg_type]).lstrip('.')
                attachment = self.env['ir.attachment'].sudo().create({
                    'name': f'wechat-{self.id}.{extension}',
                    'raw': raw,
                    'res_id': channel.id,
                    'res_model': 'discuss.channel',
                })
                self.write({'attachment_id': attachment.id, 'media_state': 'done'})
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the queue
            code = exc.code if isinstance(exc, WechatError) else type(exc).__name__
            tries = self.media_tries + 1
            gone = code == EXPIRED_MEDIA or tries >= MAX_MEDIA_TRIES
            _logger.warning('WeChat media of message %s not downloaded: %s', self.id, code,
                            exc_info=not isinstance(exc, WechatError))
            self.write({'media_state': 'failed' if gone else 'pending', 'media_tries': tries})
            if not gone:
                return
        channel._qing_wechat_post_inbound(self)


    _name = 'qing.wechat.message'

    _description = 'WeChat Message'

    _order = 'message_time desc, id desc'

    _check_company_auto = True

    _remote_unique = models.Constraint('unique(account_id, remote_uid)', 'This message was already received.')

    @api.model
    def _content_of(self, data):
        if data.get('MsgType') == 'location':
            return f"{data.get('Label', '')} ({data.get('Location_X', '')}, {data.get('Location_Y', '')})"
        if data.get('MsgType') == 'link':
            return f"{data.get('Title', '')} {data.get('Url', '')}".strip()
        return data.get('Content') or data.get('Recognition') or ''

    @api.model
    def _receive(self, account, data):
        """Store an inbound callback once. Return ``(message, duplicate)``.

        WeChat retries a callback three times when the reply is slow, so the
        message ID, or a digest of the event fields, identifies a delivery.
        """
        msg_type = data.get('MsgType') or 'other'
        if data.get('MsgId'):
            remote_uid = 'msg:' + data['MsgId']
        elif msg_type == 'event' and data.get('MsgID'):
            remote_uid = 'event:' + snapshot_digest({
                'event': (data.get('Event') or '').lower(), 'message_id': data['MsgID'],
            })
        else:
            remote_uid = 'event:' + snapshot_digest({
                key: data.get(key, '') for key in ('FromUserName', 'CreateTime', 'Event', 'EventKey')
            })
        Message = self.sudo()
        self.env.cr.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))',
                            [f'qing-wechat-in:{account.id}:{remote_uid}'])
        existing = Message.search([('account_id', '=', account.id), ('remote_uid', '=', remote_uid)], limit=1)
        if existing:
            return existing, True
        follower = self.env['qing.wechat.follower']._get_or_create(account, data['FromUserName'])
        event = (data.get('Event') or '').lower()
        # Only followers can message an Official Account, so any message means "following".
        follower_values = {'last_interaction': fields.Datetime.now(), 'subscribed': True}
        if event == 'subscribe':
            follower_values.update(subscribe_time=_timestamp(data.get('CreateTime')))
            if (data.get('EventKey') or '').startswith('qrscene_'):
                follower_values['qr_scene'] = data['EventKey'][len('qrscene_'):]
        elif event == 'unsubscribe':
            follower_values = {'subscribed': False}
        elif event in SYSTEM_EVENTS:
            # Delivery reports are not follower actions and do not open the reply window.
            follower_values = {}
        stamp = min(_timestamp(data.get('CreateTime')), fields.Datetime.now())
        if follower_values and (not follower.last_interaction or stamp >= follower.last_interaction):
            follower_values['last_interaction'] = stamp
            follower.write(follower_values)
            if msg_type != 'event':
                follower._open_service_window(stamp, short=False)
            elif event in ('subscribe', 'scan', 'click', 'scancode_push', 'scancode_waitmsg'):
                follower._open_service_window(stamp, short=True)
            elif event == 'unsubscribe':
                follower._stop_notifications(cancel_replies=True)
        queued = not self._legacy_pro_dispatch() or event in ('subscribe', 'scan')
        message = Message.create({
            'account_id': account.id,
            'content': self._content_of(data)[:MAX_CONTENT_LENGTH],
            'direction': 'in',
            'event': event or False,
            'event_key': (data.get('EventKey') or '')[:256] or False,
            'follower_id': follower.id,
            'media_uid': data.get('MediaId') or False,
            'message_time': _timestamp(data.get('CreateTime')),
            'msg_type': msg_type if msg_type in KNOWN_TYPES else 'other',
            'payload': json.dumps(data, ensure_ascii=False),
            'remote_uid': remote_uid,
            'inbound_pending': queued,
        })
        if queued:
            self.env.ref('qing_wechat.cron_process_inbound').sudo()._trigger()
        return message, False

    def _inbound_data(self):
        self.ensure_one()
        return json.loads(self.payload or '{}')

    @api.model
    def _cron_process_inbound(self, limit=50):
        pending = self.sudo().search([
            ('inbound_pending', '=', True), ('next_attempt_at', '<=', fields.Datetime.now()),
        ], order='id', limit=limit)
        for row in pending:
            with locked_job_environment(self.env.registry, f'qing-wechat-inbound:{row.id}') as env:
                if env is None:
                    continue
                message = env[self._name].browse(row.id).exists()
                if not message.inbound_pending:
                    continue
                try:
                    with env.cr.savepoint():
                        message._process_inbound()
                        message.inbound_pending = False
                    env.cr.commit()
                except Exception as exc:
                    attempts = message.attempt_count + 1
                    message.write({'attempt_count': attempts, 'error': type(exc).__name__,
                                   'next_attempt_at': fields.Datetime.now() + timedelta(seconds=30 * attempts),
                                   'inbound_pending': attempts < 8, 'state': 'done' if attempts < 8 else 'failed'})
                    env.cr.commit()
                    _logger.exception('Unable to process WeChat inbound message %s', row.id)

    def _process_inbound(self):
        for message in self:
            if message.event == 'templatesendjobfinish':
                message._finish_template_job()
            elif message.msg_type in MEDIA_MESSAGES and message.media_uid:
                message.media_state = 'pending'
                self.env.ref('qing_wechat.cron_fetch_media').sudo()._trigger()
            elif message.msg_type != 'event':
                message.follower_id.write({'needs_reply': True, 'conversation_state': 'open'})
                message.follower_id._ensure_discuss_channel()._qing_wechat_post_inbound(message)
            else:
                message.follower_id._apply_scan_event(message)

    def _finish_template_job(self):
        self.ensure_one()
        data = self._inbound_data()
        sent = self.sudo().search([('account_id', '=', self.account_id.id),
                                   ('remote_uid', '=', 'tpl:%s' % data.get('MsgID'))], limit=1)
        status = data.get('Status') or ''
        if not sent:
            # A delivery receipt can arrive before the worker commits the provider message ID.
            inflight = self.search_count([('account_id', '=', self.account_id.id),
                                          ('follower_id', '=', self.follower_id.id),
                                          ('msg_type', '=', 'template'), ('state', '=', 'sending')], limit=1)
            if inflight:
                raise RuntimeError('Template receipt is waiting for the corresponding send result')
            return
        state = {'success': 'delivered', 'failed:user block': 'refused'}.get(status, 'failed')
        sent.write({'state': state, 'error': False if state == 'delivered' else status[:256]})
        if state == 'refused':
            sent.follower_id._stop_notifications()

    @api.model
    def _enqueue(self, follower, kind, key, content, *, attachment=None, payload=None, binding=None):
        follower.ensure_one()
        domain = [('account_id', '=', follower.account_id.id), ('request_key', '=', key)]
        Message = self.sudo()
        existing = Message.search(domain, limit=1)
        if existing:
            return existing
        message = Message.create({
            'account_id': follower.account_id.id, 'follower_id': follower.id, 'direction': 'out',
            'msg_type': kind, 'content': content[:MAX_CONTENT_LENGTH], 'message_time': fields.Datetime.now(),
            'request_key': key, 'state': 'queued', 'attachment_id': attachment.id if attachment else False,
            'payload': json.dumps(payload) if payload else False, 'binding_id': binding.id if binding else False,
        })
        self.env.ref('qing_wechat.cron_send').sudo()._trigger()
        return message

    @api.model
    def _cron_send(self, limit=30):
        now = fields.Datetime.now()
        stale = [('state', '=', 'sending'), ('write_date', '<', now - timedelta(minutes=15))]
        for row in self.sudo().search(stale, limit=limit):
            with locked_job_environment(self.env.registry, f'qing-wechat-outbound:{row.id}') as env:
                if env is None:
                    continue
                message = env[self._name].browse(row.id).exists()
                if message.state == 'sending' and message.write_date < stale[-1][2]:
                    message.write({'state': 'unknown', 'error': 'worker_interrupted'})
                    env.cr.commit()
        self.env.cr.execute('''
            SELECT due.id
              FROM qing_wechat_message due
             WHERE due.state IN ('queued', 'retry') AND due.next_attempt_at <= %s
               AND NOT EXISTS (
                   SELECT 1 FROM qing_wechat_message previous
                    WHERE previous.follower_id = due.follower_id AND previous.id < due.id
                      AND (previous.state = 'sending'
                           OR (previous.state IN ('queued', 'retry') AND previous.next_attempt_at > %s))
               )
             ORDER BY due.id
             LIMIT %s
        ''', [now, now, limit])
        for (message_id,) in self.env.cr.fetchall():
            with locked_job_environment(self.env.registry, f'qing-wechat-outbound:{message_id}') as env:
                if env is not None:
                    env[self._name].browse(message_id)._do_send()

    def _do_send(self):
        if self.state not in ('queued', 'retry') or self.next_attempt_at > fields.Datetime.now():
            return
        follower = self.follower_id
        follower.lock_for_update()
        follower.invalidate_recordset()
        self.invalidate_recordset()
        if self.state not in ('queued', 'retry'):
            return
        earlier = self.search_count([('follower_id', '=', follower.id), ('direction', '=', 'out'),
                                     ('id', '<', self.id), ('state', 'in', ['queued', 'retry', 'sending'])], limit=1)
        if earlier:
            return
        if not self.account_id.active or not follower.subscribed or (
                self.msg_type == 'template' and not self._template_still_allowed()):
            self.state = 'cancelled'
            self.env.cr.commit()
            return
        if self.msg_type != 'template' and (not follower.service_until or follower.service_until <= fields.Datetime.now()):
            self.write({'state': 'failed', 'error': 'service_window_expired'})
            self.env.cr.commit()
            return
        self.write({'state': 'sending', 'attempt_count': self.attempt_count + 1})
        self.env.cr.commit()
        try:
            remote_uid = self._send_to_wechat()
        except WechatError as exc:
            if exc.code in ('network', 'missing_msgid'):
                state = 'unknown'
            elif exc.code in ('-1', '40001', '42001', '45009') and self.attempt_count < 5:
                state = 'retry'
            else:
                state = 'failed'
            self.write({'state': state, 'error': exc.code,
                        'attempt_log': self._attempt_log(state, exc.code),
                        'next_attempt_at': fields.Datetime.now() + timedelta(seconds=30 * 2 ** self.attempt_count)})
        except Exception:
            _logger.exception('Uncertain result sending WeChat message %s', self.id)
            self.write({'state': 'unknown', 'error': 'internal_error',
                        'attempt_log': self._attempt_log('unknown', 'internal_error')})
        else:
            self.write({'state': 'accepted', 'remote_uid': remote_uid or False, 'error': False,
                        'attempt_log': self._attempt_log('accepted')})
        if self.state in ('failed', 'unknown') and follower.discuss_channel_id:
            follower.discuss_channel_id._qing_wechat_report_send_state(self)
        self.env.cr.commit()

    def _attempt_log(self, outcome, code=None):
        return [*(self.attempt_log or []), {
            'time': fields.Datetime.to_string(fields.Datetime.now()), 'outcome': outcome, 'code': code,
        }]

    def _send_to_wechat(self):
        client = self.account_id._api()
        recipient = self.follower_id.openid
        if self.msg_type == 'template':
            data = self._inbound_data()
            msgid = messaging.send_template(client, recipient, data['template'], data['variables'], data.get('url'),
                                            client_msg_id=self.request_key)
            return f'tpl:{msgid}'
        if self.msg_type == 'text':
            client.send_text(recipient, self.content)
        else:
            file = self.attachment_id
            media_id = messaging.upload_temporary(client, self.msg_type, file.name, file.raw, file.mimetype)
            messaging.send_media(client, recipient, self.msg_type, media_id, title=file.name)
        return False

    def _template_still_allowed(self):
        return self.binding_id._can_notify(self._inbound_data().get('scenario'))

    @api.model
    def _record_outbound(self, follower, content, reply_rule=None, error=None):
        return self.sudo().create({
            'account_id': follower.account_id.id,
            'author_id': self.env.uid if not reply_rule else False,
            'content': content[:MAX_CONTENT_LENGTH],
            'direction': 'out',
            'error': error or False,
            'follower_id': follower.id,
            'message_time': fields.Datetime.now(),
            'msg_type': 'text',
            'reply_rule_id': reply_rule.id if reply_rule else False,
            'state': 'failed' if error else 'done',
        })

    attachment_id = fields.Many2one('ir.attachment', string='File', readonly=True, ondelete='set null')

    media_state = fields.Selection(MEDIA_STATES, string='File status', readonly=True, index='btree_not_null')

    media_tries = fields.Integer(readonly=True)

    attempt_count = fields.Integer(readonly=True)

    attempt_log = fields.Json(readonly=True)

    binding_id = fields.Many2one('qing.wechat.binding', readonly=True, ondelete='set null')

    next_attempt_at = fields.Datetime(default=fields.Datetime.now, readonly=True, index=True)

    passive_reply = fields.Text(readonly=True, copy=False)

    request_key = fields.Char(readonly=True, copy=False)

    _request_unique = models.Constraint('unique(account_id, request_key)', 'This WeChat message is already queued.')

    inbound_pending = fields.Boolean(index='btree_not_null', copy=False)

    account_id = fields.Many2one('qing.wechat.account', required=True, ondelete='cascade', index=True)

    author_id = fields.Many2one('res.users', string='Sent by', readonly=True)

    company_id = fields.Many2one(related='account_id.company_id', store=True, index=True)

    content = fields.Text(readonly=True)

    direction = fields.Selection(DIRECTIONS, required=True, readonly=True)

    error = fields.Char(readonly=True)

    event = fields.Char(readonly=True)

    event_key = fields.Char(readonly=True)

    follower_id = fields.Many2one('qing.wechat.follower', required=True, ondelete='cascade', index=True)

    media_uid = fields.Char(string='Media ID', readonly=True)

    message_time = fields.Datetime(string='Time', required=True, readonly=True)

    msg_type = fields.Selection(MESSAGE_TYPES, string='Type', required=True, readonly=True)

    partner_id = fields.Many2one(related='follower_id.partner_id', string='Contact')

    payload = fields.Text(readonly=True, groups='qing_wechat.group_manager')

    remote_uid = fields.Char(readonly=True, copy=False)

    reply_rule_id = fields.Many2one('qing.wechat.reply.rule', string='Automatic reply', readonly=True,
                                    ondelete='set null')

    state = fields.Selection(STATES, default='done', required=True, readonly=True)
