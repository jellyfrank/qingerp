import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from odoo.addons.mail.tools.discuss import Store

SUBSCRIBE_SCENES = [
    ('ADD_SCENE_SEARCH', 'Account search'),
    ('ADD_SCENE_ACCOUNT_MIGRATION', 'Account migration'),
    ('ADD_SCENE_WECHAT_ADVERTISEMENT', 'Advertisement'),
    ('ADD_SCENE_REPRINT', 'Reprint'),
    ('ADD_SCENE_LIVESTREAM', 'Live stream'),
    ('ADD_SCENE_CHANNELS', 'Channels'),
    ('ADD_SCENE_PROFILE_CARD', 'Business card'),
    ('ADD_SCENE_QR_CODE', 'QR code'),
    ('ADD_SCENE_PROFILE_LINK', 'Article name link'),
    ('ADD_SCENE_PROFILE_ITEM', 'Article menu'),
    ('ADD_SCENE_PAID', 'After payment'),
    ('ADD_SCENE_OTHERS', 'Other'),
]
SCENE_CODES = frozenset(code for code, _label in SUBSCRIBE_SCENES)
LOGIN_TOKEN_TTL = timedelta(minutes=2)
# WeChat accepts customer-service messages within 48 hours of the follower's last action.
REPLY_WINDOW = timedelta(hours=48)


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class WechatFollower(models.Model):
    def _ensure_discuss_channel(self):
        """Return the follower's Discuss chat, creating it with the current agents."""
        self.ensure_one()
        self.env.cr.execute('SELECT id FROM qing_wechat_follower WHERE id = %s FOR UPDATE', [self.id])
        follower = self.sudo()
        follower.invalidate_recordset(['discuss_channel_id'])
        if not follower.discuss_channel_id:
            channel = self.env['discuss.channel'].sudo().with_context(install_mode=True).create({
                'name': self.env._('WeChat · %s', follower.display_name),
                'channel_type': 'group',
                'description': self.env._('Messages posted here are sent to the follower in WeChat.'),
                'image_128': self.env['discuss.channel']._qing_wechat_avatar(),
                'qing_wechat_follower_id': follower.id,
                'channel_member_ids': [(0, 0, {'partner_id': partner.id}) for partner in (follower._service_users() | follower._company_managers()).partner_id],
            })
            follower.discuss_channel_id = channel
        follower._sync_discuss_members()
        return follower.discuss_channel_id

    def _service_users(self):
        """Agents of this follower: the assigned one, else the contact's salesperson, else the team."""
        self.ensure_one()
        follower = self.sudo()
        account = follower.account_id

        def eligible(users):
            return users.filtered(lambda user: user.active and not user.share and account.company_id in user.company_ids
                                  and user.has_group('qing_wechat.group_user'))
        for candidate in (follower.service_user_id, follower.partner_id.commercial_partner_id.user_id):
            if eligible(candidate):
                return eligible(candidate)
        return eligible(account.service_user_ids)

    def _company_managers(self):
        managers = self.env.ref('qing_wechat.group_manager').sudo().all_user_ids
        return managers.filtered(lambda user: user.active and not user.share and self.company_id in user.company_ids)

    def _sync_discuss_members(self):
        Member = self.env['discuss.channel.member'].sudo()
        for follower in self.sudo().filtered('discuss_channel_id'):
            partners = (follower._service_users() | follower._company_managers()).partner_id
            members = follower.discuss_channel_id.channel_member_ids
            members.filtered(lambda member: member.partner_id not in partners).unlink()
            for partner in partners - members.exists().partner_id:
                Member.create({'channel_id': follower.discuss_channel_id.id, 'partner_id': partner.id})

    def action_open_discuss(self):
        self.ensure_one()
        if self.env.user not in self._service_users() and not self.env.user.has_group('qing_wechat.group_manager'):
            raise AccessError(self.env._('Only the agents of this follower can open the chat.'))
        channel = self._ensure_discuss_channel()
        if self.env.user.partner_id not in channel.channel_member_ids.partner_id:
            raise AccessError(self.env._('Assign yourself as the agent or join the customer service team first.'))
        return {'type': 'ir.actions.client', 'tag': 'qing_wechat.open_chat',
                'params': {'channel_id': channel.id}}

    def write(self, vals):
        if not self.env.su:
            protected = {'account_id', 'openid', 'user_id', 'subscribed', 'last_interaction', 'service_agent_ids',
                         'service_remaining', 'service_until', 'service_event_at', 'short_event_at', 'short_until',
                         'short_remaining', 'notification_blocked', 'discuss_channel_id'}
            if protected.intersection(vals):
                raise AccessError(self.env._('These WeChat fields are managed by the connector.'))
            if {'service_user_id', 'partner_id'} & vals.keys() and not self.env.user.has_group('qing_wechat.group_manager'):
                raise AccessError(self.env._('Only a WeChat manager can change the contact or agent.'))
        result = super().write(vals)
        if {'service_user_id', 'partner_id'} & set(vals):
            self._sync_discuss_members()
        if {'service_remaining', 'service_until', 'subscribed'} & set(vals):
            for channel in self.sudo().discuss_channel_id:
                Store(bus_channel=channel).add(channel, '_store_channel_fields')
        return result


    _name = 'qing.wechat.follower'
    _inherit = ['mail.activity.mixin']

    _description = 'WeChat Follower'

    _order = 'last_interaction desc, id desc'

    _check_company_auto = True

    _openid_unique = models.Constraint('unique(account_id, openid)', 'This follower already exists.')

    _user_unique = models.Constraint('unique(account_id, user_id)',
                                     'A user can be bound to only one follower per Official Account.')

    @api.depends('remark', 'partner_id.name', 'openid')
    def _compute_display_name(self):
        for follower in self:
            suffix = (follower.openid or '')[-6:]
            follower.display_name = (follower.remark or follower.partner_id.name
                                     or self.env._('WeChat follower %s', suffix))

    @api.depends('subscribed', 'service_remaining', 'service_until')
    def _compute_can_reply(self):
        now = fields.Datetime.now()
        for follower in self:
            follower.can_reply = bool(follower.subscribed and follower.service_remaining > 0
                                      and follower.service_until and follower.service_until > now)

    def _consume_login_token(self, token):
        """Accept the one-time sign-in token issued by :meth:`_issue_login_token` once."""
        self.ensure_one()
        follower = self.sudo()
        if not isinstance(token, str):
            return False
        follower.lock_for_update()
        follower.invalidate_recordset(['login_token_hash', 'login_token_expiry'])
        expected, expiry = follower.login_token_hash, follower.login_token_expiry
        if not (token and expected and expiry and expiry > fields.Datetime.now()):
            return False
        if not hmac.compare_digest(_token_hash(token), expected):
            return False
        follower.write({'login_token_hash': False, 'login_token_expiry': False})
        return True

    @api.model
    def _get_or_create(self, account, openid):
        follower = self.sudo().search([('account_id', '=', account.id), ('openid', '=', openid)], limit=1)
        return follower or self.sudo().create({'account_id': account.id, 'openid': openid})

    def _issue_login_token(self):
        self.ensure_one()
        token = secrets.token_urlsafe(32)
        self.sudo().write({
            'login_token_hash': _token_hash(token),
            'login_token_expiry': fields.Datetime.now() + LOGIN_TOKEN_TTL,
        })
        return token

    @api.model
    def _sync_remote(self, account, info):
        """Create or update a follower from a ``user/info`` payload."""
        openid = info.get('openid')
        if not openid:
            return self.browse()
        follower = self._get_or_create(account, openid)
        values = {
            'language': info.get('language') or False,
            'remark': info.get('remark') or follower.remark,
            'subscribed': bool(info.get('subscribe')),
            'unionid': info.get('unionid') or follower.unionid,
        }
        if info.get('subscribe_time'):
            values['subscribe_time'] = datetime.fromtimestamp(int(info['subscribe_time']), timezone.utc).replace(tzinfo=None)
        if info.get('subscribe_scene') in SCENE_CODES:
            values['subscribe_scene'] = info['subscribe_scene']
        if info.get('qr_scene_str'):
            values['qr_scene'] = info['qr_scene_str']
        follower.write(values)
        return follower

    def _check_agent(self):
        self.ensure_one()
        self.check_access('read')
        if not self.env.su and not (self.env.user in self._service_users()
                                    or self.env.user.has_group('qing_wechat.group_manager')):
            raise AccessError(self.env._('Only agents of this follower may access the conversation.'))

    @api.depends('service_user_id.active', 'partner_id.commercial_partner_id.user_id.active',
                 'account_id.service_user_ids.active', 'account_id.company_id',
                 'service_user_id.company_ids', 'account_id.service_user_ids.company_ids',
                 'partner_id.commercial_partner_id.user_id.company_ids',
                 'service_user_id.group_ids', 'account_id.service_user_ids.group_ids',
                 'partner_id.commercial_partner_id.user_id.group_ids')
    def _compute_service_agents(self):
        for follower in self:
            follower.service_agent_ids = follower._service_users()

    def _open_service_window(self, stamp, *, short):
        self.ensure_one()
        prefix = 'short' if short else 'service'
        self.lock_for_update()
        self.invalidate_recordset()
        previous = self[f'{prefix}_event_at']
        if previous and stamp <= previous:
            return
        self.write({f'{prefix}_event_at': stamp, f'{prefix}_remaining': 3 if short else 5,
                    f'{prefix}_until': stamp + (timedelta(minutes=1) if short else timedelta(hours=48))})

    def _reserve_replies(self, count):
        self._check_agent()
        follower = self.sudo()
        follower.lock_for_update()
        follower.invalidate_recordset()
        if not follower.can_reply or follower.service_remaining < count:
            raise ValidationError(self.env._('There are not enough replies left in the estimated service window.'))
        follower.write({'service_remaining': follower.service_remaining - count, 'needs_reply': False})

    def _stop_notifications(self, *, cancel_replies=False):
        self.write({'notification_blocked': True})
        domain = [('follower_id', 'in', self.ids), ('state', 'in', ['queued', 'retry'])]
        if not cancel_replies:
            domain.append(('msg_type', '=', 'template'))
        self.env['qing.wechat.message'].sudo().search(domain).write({'state': 'cancelled'})

    def _apply_scan_event(self, message):
        if message.event not in ('subscribe', 'scan') or not message.event_key:
            return
        scene = message.event_key.removeprefix('qrscene_')
        if not scene.startswith('qing-'):
            return
        binding = self.env['qing.wechat.binding'].sudo().search([
            ('account_id', '=', self.account_id.id), ('scene', '=', scene),
        ], limit=1)
        if binding:
            binding._claim(self)

    def action_close_conversation(self):
        self._check_agent()
        self.write({'conversation_state': 'closed', 'needs_reply': False})

    def action_schedule_reply(self):
        self._check_agent()
        self.activity_schedule('mail.mail_activity_data_todo', summary=self.env._('Follow up on WeChat'))

    conversation_state = fields.Selection([('open', 'Open'), ('closed', 'Closed')], required=True, default='open')
    needs_reply = fields.Boolean(readonly=True)
    notification_blocked = fields.Boolean(readonly=True)
    service_agent_ids = fields.Many2many('res.users', compute='_compute_service_agents', store=True)
    service_event_at = fields.Datetime(readonly=True)
    service_remaining = fields.Integer(readonly=True)
    service_until = fields.Datetime(readonly=True)
    short_event_at = fields.Datetime(readonly=True)
    short_remaining = fields.Integer(readonly=True)
    short_until = fields.Datetime(readonly=True)

    discuss_channel_id = fields.Many2one('discuss.channel', string='Chat', readonly=True, copy=False, ondelete='set null')

    service_user_id = fields.Many2one('res.users', string='Agent', domain=[('share', '=', False)],
                                      help='Receives this follower\'s messages in Discuss. Defaults to the '
                                           'contact\'s salesperson, then the account\'s customer service team.')

    account_id = fields.Many2one('qing.wechat.account', required=True, ondelete='cascade', index=True)

    can_reply = fields.Boolean(compute='_compute_can_reply',
                               help='WeChat accepts messages within 48 hours of the follower\'s last action.')

    company_id = fields.Many2one(related='account_id.company_id', store=True, index=True)

    language = fields.Char()

    last_interaction = fields.Datetime(readonly=True)

    login_token_expiry = fields.Datetime(groups='base.group_system', copy=False)

    login_token_hash = fields.Char(groups='base.group_system', copy=False)

    message_ids = fields.One2many('qing.wechat.message', 'follower_id')

    openid = fields.Char(string='OpenID', required=True, readonly=True, index=True)

    partner_id = fields.Many2one('res.partner', string='Contact', index='btree_not_null', check_company=True)

    qr_scene = fields.Char(string='QR scene', readonly=True)

    remark = fields.Char()

    subscribe_scene = fields.Selection(SUBSCRIBE_SCENES, string='Source', readonly=True)

    subscribe_time = fields.Datetime(string='Followed on', readonly=True)

    subscribed = fields.Boolean(string='Following', readonly=True)

    unionid = fields.Char(string='UnionID', readonly=True, index='btree_not_null')

    user_id = fields.Many2one('res.users', string='Signs in as', readonly=True, copy=False, index='btree_not_null',
                              help='Bound by the user from the WeChat browser; enables sign-in without a password.')

    def action_create_partner(self):
        """Create a contact for followers that have none and link it."""
        self.check_access('write')
        Partner = self.env['res.partner']
        for follower in self.filtered(lambda record: not record.partner_id):
            follower._check_agent()
            follower.sudo().partner_id = Partner.create({
                'name': follower.display_name,
                'company_id': follower.company_id.id,
                'comment': self.env._('Created from WeChat follower %s', follower.openid),
            })
        return self.partner_id._qing_view_action('base.action_partner_form', 'base.view_partner_form')

    def action_open_compose(self):
        self.ensure_one()
        if not self.env.user.has_group('qing_wechat.group_user'):
            raise AccessError(self.env._('WeChat access is unavailable.'))
        if not self.can_reply:
            raise ValidationError(self.env._('WeChat only accepts messages within 48 hours of the follower\'s last action.'))
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('Send WeChat message'),
            'res_model': 'qing.wechat.compose',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'default_follower_id': self.id},
        }

    def action_unbind_user(self):
        self.check_access('write')
        if not self.env.user.has_group('qing_wechat.group_manager'):
            raise AccessError(self.env._('Only a WeChat manager can remove a sign-in binding.'))
        self.sudo().write({'user_id': False, 'login_token_hash': False, 'login_token_expiry': False})
        return self._qing_notify(self.env._('The sign-in binding was removed.'), notification_type='success', reload=True)
