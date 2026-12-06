"""Glue between Official Accounts and the wechatpy SDK (``odoo-wechatpy``).

The SDK does the HTTP calls, token refresh, signatures and encryption. This
module only keeps the access token on the account record, so every worker
shares it, and turns SDK and network errors into :class:`WechatError`.
"""
import calendar
import re
from datetime import datetime, timedelta, timezone

import requests
from wechatpy import WeChatClient, WeChatOAuth
from wechatpy.exceptions import WeChatException
from wechatpy.session import SessionStorage

# Refresh a cached token this long before WeChat expires it.
TOKEN_MARGIN = timedelta(minutes=5)
FOLLOWER_PAGE_SIZE = 10000
USER_INFO_BATCH_SIZE = 100
TIMEOUT = (5, 20)


class WechatError(Exception):
    def __init__(self, code='network', message=''):
        super().__init__(f'{code}: {message}' if message else str(code))
        self.code = str(code)
        self.message = message


def _utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class AccountSession(SessionStorage):
    """wechatpy session storage backed by the account's token fields."""

    def __init__(self, account):
        self.account = account.sudo()

    def _valid_expiry(self):
        expiry = self.account.access_token_expiry
        return expiry if self.account.access_token and expiry and expiry - TOKEN_MARGIN > _utc_now() else None

    def get(self, key, default=None):
        expiry = self._valid_expiry()
        if not expiry:
            return default
        if key.endswith('_access_token'):
            return self.account.access_token
        if key.endswith('_expires_at'):
            return calendar.timegm(expiry.timetuple())
        return default

    def set(self, key, value, ttl=None):
        if key.endswith('_access_token'):
            self.account.write({
                'access_token': value,
                'access_token_expiry': _utc_now() + timedelta(seconds=int(ttl or 7200)),
            })

    def delete(self, key):
        if key.endswith('_access_token'):
            self.account.write({'access_token': False, 'access_token_expiry': False})


def authorize_url(app_id, redirect_uri, state):
    """In-WeChat web authorization URL (``snsapi_base``, silent)."""
    return WeChatOAuth(app_id, '', redirect_uri, scope='snsapi_base', state=state).authorize_url


class OfficialAccountAPI:
    """The calls QingERP makes, each one a single wechatpy call."""

    def __init__(self, account):
        if not re.fullmatch(r'wx[0-9a-f]{16}', account.app_id or ''):
            raise WechatError('configuration', 'Invalid AppID')
        if not account.app_secret:
            raise WechatError('configuration', 'Missing AppSecret')
        self.app_id = account.app_id
        self.app_secret = account.app_secret
        self.client = WeChatClient(account.app_id, account.app_secret, session=AccountSession(account), timeout=TIMEOUT)

    def call(self, method, *args, **kwargs):
        """Run an SDK method and normalize its failures."""
        try:
            return method(*args, **kwargs)
        except WeChatException as exc:
            raise WechatError(exc.errcode if exc.errcode is not None else 'network', exc.errmsg or '') from exc
        except requests.RequestException as exc:
            raise WechatError('network') from exc

    def fetch_token(self):
        return self.call(self.client.fetch_access_token)

    def follower_page(self, next_openid=None):
        """Return ``(openids, next_openid)``; an empty ``next_openid`` ends the list."""
        data = self.call(self.client.user.get_followers, next_openid)
        openids = (data.get('data') or {}).get('openid') or []
        return openids, data.get('next_openid') or ''

    def follower_info(self, openids):
        """Batch user info, at most :data:`USER_INFO_BATCH_SIZE` OpenIDs per call."""
        if len(openids) > USER_INFO_BATCH_SIZE:
            raise WechatError('batch_too_large')
        return self.call(self.client.user.get_batch, [{'openid': openid, 'lang': 'zh_CN'} for openid in openids])

    def create_menu(self, menu):
        self.call(self.client.menu.create, menu)

    def delete_menu(self):
        self.call(self.client.menu.delete)

    def send_text(self, openid, content):
        """Send a customer-service text; WeChat accepts it within 48 h of the follower's last action."""
        self.call(self.client.message.send_text, openid, content)

    def oauth_openid(self, code):
        """Exchange a web authorization code for the follower OpenID."""
        if not code or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', code):
            raise WechatError('invalid_code')
        oauth = WeChatOAuth(self.app_id, self.app_secret, '')
        data = self.call(oauth.fetch_access_token, code)
        if not data.get('openid'):
            raise WechatError('missing_openid')
        return data['openid']
