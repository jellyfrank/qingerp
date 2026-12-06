from odoo import http
from odoo.exceptions import UserError
from odoo.http import request

from .oauth import WechatOAuth
from ..models.wechat_binding import SCENARIOS


class WechatPortal(WechatOAuth):
    def _settings_path(self):
        return '/my/wechat'

    def _notification_accounts(self):
        return request.env['qing.wechat.account'].sudo().search([
            ('active', '=', True), ('company_id', '=', request.env.user.company_id.id),
        ])

    def _notification_requests(self):
        return request.env['qing.wechat.binding'].sudo().search([
            ('user_id', '=', request.env.uid), ('partner_id', '=', request.env.user.partner_id.id),
            ('account_id', 'in', self._notification_accounts().ids), ('state', '!=', 'revoked'),
        ])

    @http.route('/my/wechat', type='http', auth='user', website=True, methods=['GET'])
    def notification_settings(self):
        rows = self._notification_requests()
        return request.render('qing_wechat.portal_wechat_settings', {
            'accounts': self._notification_accounts(), 'bindings': rows, 'scenarios': SCENARIOS,
            'now': request.env.cr.now(), 'settings_path': self._settings_path(),
        })

    @http.route('/my/wechat/start', type='http', auth='user', website=True, methods=['POST'])
    def notification_start(self, account_id=None, via=None, **kwargs):
        account = self._notification_accounts().filtered(lambda row: str(row.id) == account_id)
        if not account:
            return request.not_found()
        user = request.env.user
        Binding = request.env['qing.wechat.binding'].sudo()
        user.sudo().lock_for_update()
        if via != 'oauth' and Binding.search_count([('user_id', '=', user.id), ('account_id', '=', account.id),
                                 ('state', '=', 'confirmed')], limit=1):
            return request.redirect(self._settings_path())
        if via == 'oauth':
            return self._start(account, 'notification', self._settings_path())
        pending = self._notification_requests().filtered(
            lambda row: row.account_id == account and row.state in ('new', 'pending'))
        pending.write({'state': 'revoked'})
        Binding._new_invitation(account, user.partner_id, user)
        return request.redirect(self._settings_path())

    @http.route('/my/wechat/change', type='http', auth='user', website=True, methods=['POST'])
    def notification_change(self, binding_id=None, operation=None, **data):
        binding = self._notification_requests().filtered(lambda row: str(row.id) == binding_id)
        if not binding:
            return request.not_found()
        if operation == 'confirm':
            try:
                binding._confirm(request.env.user)
            except UserError:
                return self._result(request.env._('WeChat notifications'), request.env._('This binding request has expired.'), 400)
        elif operation == 'revoke':
            binding.write({'state': 'revoked'})
        elif operation == 'preferences' and binding.state == 'confirmed':
            binding.write({'disabled_scenarios': [key for key, _label in SCENARIOS if data.get(key) != 'on']})
        return request.redirect(self._settings_path())
