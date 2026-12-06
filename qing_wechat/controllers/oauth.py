import hmac
import logging
import secrets

from datetime import timedelta

from odoo import fields, http
from odoo.exceptions import AccessDenied
from odoo.http import request
from odoo.http.session import authenticate

from odoo.addons.web.controllers.utils import _get_login_redirect_url

from ..models.res_users import CREDENTIAL_TYPE
from ..services.official_api import WechatError, authorize_url

_logger = logging.getLogger(__name__)

SESSION_KEY = 'qing_wechat_oauth'


def _safe_redirect(value):
    """Keep redirects inside this database: a path, never a host."""
    if value and value.startswith('/') and not value.startswith('//') and '\\' not in value:
        return value
    return '/odoo'


class WechatOAuth(http.Controller):

    def _account(self, account_id):
        account = request.env['qing.wechat.account'].sudo().browse(account_id).exists()
        return account if account.active else account.browse()

    def _result(self, title, message, status=200):
        values = {'title': title, 'message': message}
        return request.render('qing_wechat.oauth_result', values, status=status)

    def _start(self, account, purpose, redirect):
        state = secrets.token_urlsafe(24)
        request.session[SESSION_KEY] = {
            'account_id': account.id,
            'purpose': purpose,
            'redirect': _safe_redirect(redirect),
            'state': state,
            'uid': request.session.uid,
            'expires': fields.Datetime.to_string(fields.Datetime.now() + timedelta(minutes=10)),
        }
        return request.redirect(authorize_url(account.app_id, account._oauth_redirect_uri(), state), local=False)

    @http.route('/qing_wechat/login/<int:account_id>', type='http', auth='public', readonly=False)
    def login(self, account_id, redirect=None, **kwargs):
        account = self._account(account_id)
        if not account:
            return request.not_found()
        return self._start(account, 'login', redirect)

    @http.route('/qing_wechat/bind/<int:account_id>', type='http', auth='user', readonly=False)
    def bind(self, account_id, **kwargs):
        account = self._account(account_id)
        if not account or account.company_id not in request.env.user.company_ids:
            return request.not_found()
        return self._start(account, 'bind', '/odoo')

    @http.route('/qing_wechat/oauth/<int:account_id>', type='http', auth='public', readonly=False, website=True)
    def oauth(self, account_id, code=None, state=None, **kwargs):
        pending = request.session.pop(SESSION_KEY, None) or {}
        account = self._account(account_id)
        title = request.env._('WeChat sign-in')
        if not (account and pending.get('account_id') == account.id and state
                and pending.get('expires', '') > fields.Datetime.to_string(fields.Datetime.now())
                and hmac.compare_digest(str(pending.get('state', '')), state)):
            return self._result(title, request.env._('This link has expired. Please open it again from WeChat.'), 400)
        try:
            openid = account._api().oauth_openid(code)
        except WechatError as exc:
            _logger.info('WeChat web authorization failed for account %s: %s', account.id, exc.code)
            return self._result(title, request.env._('WeChat did not confirm your identity. Please try again.'), 400)
        if pending.get('purpose') == 'notification':
            return self._bind_notifications(account, openid, pending)
        if pending.get('purpose') == 'bind':
            return self._bind(account, openid, pending)
        return self._login(account, openid, pending)

    def _bind_notifications(self, account, openid, pending):
        user = request.env.user
        if not request.session.uid or request.session.uid != pending.get('uid') or account.company_id != user.company_id:
            return request.not_found()
        follower = request.env['qing.wechat.follower'].sudo().search([
            ('account_id', '=', account.id), ('openid', '=', openid), ('subscribed', '=', True),
        ], limit=1)
        title = request.env._('WeChat notifications')
        if not follower:
            return self._result(title, request.env._('Follow the Official Account before binding.'), 400)
        Binding = request.env['qing.wechat.binding'].sudo()
        if Binding.search_count([('account_id', '=', account.id), ('user_id', '=', user.id),
                                 ('state', '=', 'confirmed')], limit=1):
            return request.redirect(pending['redirect'])
        Binding.create({
            'account_id': account.id, 'partner_id': user.partner_id.id, 'user_id': user.id,
            'follower_id': follower.id, 'state': 'pending', 'expires_at': fields.Datetime.now() + timedelta(minutes=10),
        })
        return request.redirect(pending['redirect'])

    def _bind(self, account, openid, pending):
        title = request.env._('Bind WeChat')
        uid = request.session.uid
        if not uid or uid != pending.get('uid'):
            return self._result(title, request.env._('Sign in to QingERP first, then open the binding link again.'), 403)
        Follower = request.env['qing.wechat.follower'].sudo()
        follower = Follower._get_or_create(account, openid)
        if follower.user_id and follower.user_id.id != uid:
            return self._result(title, request.env._('This WeChat account is already bound to another user.'), 409)
        Follower.search([('account_id', '=', account.id), ('user_id', '=', uid), ('id', '!=', follower.id)]).write(
            {'user_id': False})
        follower.user_id = uid
        return self._result(title, request.env._('Done. You can now sign in from the %s menu without a password.',
                                                 account.name))

    def _login(self, account, openid, pending):
        title = request.env._('WeChat sign-in')
        domain = [('account_id', '=', account.id), ('openid', '=', openid)]
        follower = request.env['qing.wechat.follower'].sudo().search(domain, limit=1)
        user = follower.user_id
        if not user or not user.active:
            return self._result(title, request.env._(
                'This WeChat account is not bound to a user yet. Open the binding link of this '
                'Official Account and sign in with your password once.'), 403)
        token = follower._issue_login_token()
        # authenticate() checks the token through its own environment on this cursor.
        request.env.cr.flush()
        credential = {'account_id': account.id, 'login': user.login, 'token': token, 'type': CREDENTIAL_TYPE}
        try:
            auth_info = authenticate(request.session, request.env, credential)
        except AccessDenied as exc:
            message = exc.args[0] if exc.args and exc.args[0] != 'Access Denied' else request.env._('Sign-in was refused.')
            return self._result(title, message, 403)
        return request.redirect(_get_login_redirect_url(auth_info['uid'], pending.get('redirect')), 303)
