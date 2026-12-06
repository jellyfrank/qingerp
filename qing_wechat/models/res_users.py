from odoo import api, models
from odoo.exceptions import AccessDenied
from odoo.http import request

CREDENTIAL_TYPE = 'qing_wechat'


class ResUsers(models.Model):
    _inherit = 'res.users'

    def _check_credentials(self, credential, env):
        try:
            return super()._check_credentials(credential, env)
        except AccessDenied:
            if credential.get('type') != CREDENTIAL_TYPE:
                raise
        # Only the browser sign-in flow issues these tokens; never accept them over RPC.
        if not (env or {}).get('interactive') or not self.env.user.active:
            raise AccessDenied()
        domain = [
            ('account_id', '=', credential.get('account_id')),
            ('account_id.active', '=', True),
            ('user_id', '=', self.env.user.id),
        ]
        follower = self.env['qing.wechat.follower'].sudo().search(domain, limit=1)
        if not follower or not follower._consume_login_token(credential.get('token')):
            raise AccessDenied()
        # The password check above failed before Qing Base could apply its IP whitelist.
        if request and not self.company_id._qing_is_login_ip_allowed(self, request.httprequest.remote_addr):
            raise AccessDenied(self.env._('Your IP address is not allowed to sign in.'))
        return {'uid': self.env.user.id, 'auth_method': CREDENTIAL_TYPE, 'mfa': 'default'}

    @api.model
    def _qing_login_log_types(self):
        return super()._qing_login_log_types() | {CREDENTIAL_TYPE}
