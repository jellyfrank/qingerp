import re
import secrets
import string
from urllib.parse import urlencode

from odoo import api, fields, models
from odoo.exceptions import AccessError, ValidationError

from ..services import messaging
from ..services.official_api import FOLLOWER_PAGE_SIZE, USER_INFO_BATCH_SIZE, OfficialAccountAPI, WechatError

MESSAGE_MODES = [
    ('plain', 'Plain text'),
    ('safe', 'Safe mode (encrypted)'),
]
MAX_FOLLOWER_PAGES = 100
TOKEN_ALPHABET = string.ascii_letters + string.digits


def _new_token():
    return ''.join(secrets.choice(TOKEN_ALPHABET) for _index in range(32))


class WechatAccount(models.Model):
    @api.constrains('service_user_ids', 'company_id')
    def _check_service_users(self):
        for account in self:
            if any(user.share or account.company_id not in user.company_ids for user in account.service_user_ids):
                raise ValidationError(self.env._('Customer service agents must be internal users of the account company.'))

    def action_sync_templates(self):
        self._assert_manager()
        try:
            remote = messaging.list_templates(self._api())
        except WechatError as exc:
            raise self._error(exc) from exc
        self.env['qing.wechat.template'].sudo()._sync_remote(self, remote)
        return self._qing_notify(self.env._('%s templates synchronized.', len(remote)), notification_type='success', reload=True)

    def action_view_templates(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('qing_wechat.action_templates')
        action.update(domain=[('account_id', '=', self.id)])
        return action


    def _compute_template_count(self):
        counts = dict(self.env['qing.wechat.template']._read_group(
            [('account_id', 'in', self.ids)], ['account_id'], ['__count']))
        for account in self:
            account.template_count = counts.get(account, 0)


    _name = 'qing.wechat.account'

    _description = 'WeChat Official Account'

    _inherit = ['mail.thread']

    _check_company_auto = True

    _app_unique = models.Constraint('unique(app_id)', 'This AppID is already configured.')

    _webhook_unique = models.Constraint('unique(webhook_key)', 'The callback key must be unique.')

    def _api(self):
        self.ensure_one()
        account = self.sudo()
        try:
            return OfficialAccountAPI(account)
        except WechatError as exc:
            raise ValidationError(self.env._('Complete the AppID and AppSecret first.')) from exc

    def _assert_manager(self):
        self.ensure_one()
        self.check_access('write')
        if not self.env.user.has_group('qing_wechat.group_manager'):
            raise AccessError(self.env._('Only a WeChat manager can do this.'))

    @api.constrains('active', 'company_id')
    def _check_account_limit(self):
        limit = self._qing_wechat_account_limit()
        if not limit:
            return
        Account = self.sudo().with_context(active_test=True)
        for company in self.filtered('active').company_id:
            if Account.search_count([('company_id', '=', company.id)]) > limit:
                raise ValidationError(self.env._(
                    'The community edition supports one active Official Account per company.'))

    @api.constrains('app_id', 'token', 'encoding_aes_key', 'message_mode')
    def _check_configuration(self):
        for account in self.sudo():
            if account.app_id and not (len(account.app_id) == 18 and account.app_id.startswith('wx')):
                raise ValidationError(self.env._('An AppID has 18 characters and starts with "wx".'))
            if not re.fullmatch(r'[A-Za-z0-9]{3,32}', account.token or ''):
                raise ValidationError(self.env._('The token must have 3 to 32 letters or digits.'))
            if account.encoding_aes_key and not re.fullmatch(r'[A-Za-z0-9+/]{43}', account.encoding_aes_key):
                raise ValidationError(self.env._('The EncodingAESKey must have 43 letters or digits.'))
            if account.message_mode == 'safe' and not account.encoding_aes_key:
                raise ValidationError(self.env._('Safe mode needs the EncodingAESKey.'))

    def _compute_callback_url(self):
        for account in self:
            account.callback_url = f'{account.get_base_url()}/qing_wechat/callback/{account.webhook_key}'

    def _compute_counts(self):
        Follower = self.env['qing.wechat.follower']
        domain = [('account_id', 'in', self.ids), ('subscribed', '=', True)]
        counts = dict(Follower._read_group(domain, ['account_id'], ['__count']))
        for account in self:
            account.follower_count = counts.get(account, 0)

    def _compute_login_url(self):
        for account in self:
            account.login_url = account._login_url('/odoo') if account.id else False
            account.bind_url = f'{account.get_base_url()}/qing_wechat/bind/{account.id}' if account.id else False

    def _error(self, exc):
        """Turn a provider error into a message for the user."""
        if exc.code.isdigit():
            return ValidationError(self.env._('WeChat returned error %(code)s: %(message)s',
                                              code=exc.code, message=exc.message or '-'))
        return ValidationError(self.env._('WeChat could not be reached (%s). Please try again.', exc.code))

    def _login_url(self, redirect=None):
        """Absolute URL that signs a bound follower in from the WeChat browser."""
        self.ensure_one()
        query = f'?{urlencode({"redirect": redirect})}' if redirect else ''
        return f'{self.get_base_url()}/qing_wechat/login/{self.id}{query}'

    def _oauth_redirect_uri(self):
        self.ensure_one()
        return f'{self.get_base_url()}/qing_wechat/oauth/{self.id}'

    @api.model
    def _qing_wechat_account_limit(self):
        """Active accounts allowed per company; ``0`` means unlimited."""
        return 1

    access_token = fields.Char(groups='base.group_system', copy=False)

    access_token_expiry = fields.Datetime(groups='base.group_system', copy=False)

    active = fields.Boolean(default=True)

    app_id = fields.Char(string='AppID', required=True, copy=False, tracking=True)

    app_secret = fields.Char(string='AppSecret', groups='qing_wechat.group_manager', copy=False)

    bind_url = fields.Char(compute='_compute_login_url',
                           help='Users open this link in WeChat once and sign in with their password to bind.')

    callback_url = fields.Char(compute='_compute_callback_url')

    service_user_ids = fields.Many2many('res.users', 'qing_wechat_account_service_user_rel', 'account_id', 'user_id',
                                        string='Customer service team', domain=[('share', '=', False)],
                                        help='Receive follower messages in Discuss when no salesperson is assigned.')

    template_count = fields.Integer(compute="_compute_template_count")

    company_id = fields.Many2one('res.company', default=lambda self: self.env.company, required=True, index=True)

    encoding_aes_key = fields.Char(string='EncodingAESKey', groups='qing_wechat.group_manager', copy=False)

    follower_count = fields.Integer(compute='_compute_counts')

    login_url = fields.Char(compute='_compute_login_url',
                            help='Put this link in a menu so bound users sign in from WeChat without a password.')

    message_mode = fields.Selection(MESSAGE_MODES, default='plain', required=True, tracking=True)

    name = fields.Char(required=True, tracking=True)

    original_id = fields.Char(string='Original ID', copy=False,
                              help='The gh_ identifier; filled from the first verified callback when empty.')

    token = fields.Char(default=lambda self: _new_token(), required=True, groups='qing_wechat.group_manager', copy=False)

    webhook_key = fields.Char(default=lambda self: secrets.token_urlsafe(24), readonly=True, copy=False)

    def action_clear_menu(self):
        self._assert_manager()
        try:
            self._api().delete_menu()
        except WechatError as exc:
            raise self._error(exc) from exc
        return self._qing_notify(self.env._('The WeChat menu was removed.'), notification_type='success')

    def action_publish_menu(self):
        self._assert_manager()
        payload = self.env['qing.wechat.menu']._payload(self)
        if not payload['button']:
            raise ValidationError(self.env._('Add at least one menu item first.'))
        try:
            self._api().create_menu(payload)
        except WechatError as exc:
            raise self._error(exc) from exc
        return self._qing_notify(self.env._('The menu was published. WeChat clients may take a few minutes to show it.'),
                                 notification_type='success')

    def action_regenerate_callback(self):
        """Issue a new callback key and token, e.g. after the old ones leaked."""
        self._assert_manager()
        self.sudo().write({'token': _new_token(), 'webhook_key': secrets.token_urlsafe(24)})
        return self._qing_notify(self.env._('Copy the new URL and token to the WeChat console.'),
                                 notification_type='warning', sticky=True, reload=True)

    def action_sync_followers(self):
        """Fetch the follower list and refresh the stored followers."""
        self._assert_manager()
        api_client = self._api()
        Follower = self.env['qing.wechat.follower'].sudo()
        seen, next_openid = set(), None
        try:
            for _page in range(MAX_FOLLOWER_PAGES):
                openids, next_openid = api_client.follower_page(next_openid)
                for start in range(0, len(openids), USER_INFO_BATCH_SIZE):
                    for info in api_client.follower_info(openids[start:start + USER_INFO_BATCH_SIZE]):
                        Follower._sync_remote(self, info)
                seen.update(openids)
                if not next_openid or len(openids) < FOLLOWER_PAGE_SIZE:
                    break
            else:
                raise ValidationError(self.env._('Too many followers to synchronize at once. Please contact support.'))
        except WechatError as exc:
            raise self._error(exc) from exc
        domain = [('account_id', '=', self.id), ('subscribed', '=', True), ('openid', 'not in', list(seen))]
        Follower.search(domain).write({'subscribed': False})
        return self._qing_notify(self.env._('%s followers synchronized.', len(seen)),
                                 notification_type='success', reload=True)

    def action_test_connection(self):
        self._assert_manager()
        try:
            self._api().fetch_token()
        except WechatError as exc:
            raise self._error(exc) from exc
        return self._qing_notify(self.env._('Connection successful.'), notification_type='success')

    def action_view_followers(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('qing_wechat.action_followers')
        action.update(domain=[('account_id', '=', self.id)], context={'default_account_id': self.id})
        return action

    def write(self, vals):
        if 'app_id' in vals and self.env['qing.wechat.follower'].sudo().search_count(
                [('account_id', 'in', self.ids)], limit=1):
            raise ValidationError(self.env._('The AppID cannot change once followers exist.'))
        result = super().write(vals)
        if 'service_user_ids' in vals:
            followers = self.env['qing.wechat.follower'].sudo().search([('account_id', 'in', self.ids)])
            followers._sync_discuss_members()
        if {'app_id', 'app_secret'} & set(vals):
            self.sudo().write({'access_token': False, 'access_token_expiry': False})
        return result
