import secrets
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from ..services.official_api import WechatError

SCENARIOS = [
    ('bound', 'Account bound'),
    ('confirmed', 'Order confirmed'),
    ('cancelled', 'Order cancelled'),
    ('shipped', 'Order shipped'),
    ('submitted', 'Ordering quotation submitted'),
    ('legacy', 'Other authorized service notifications'),
]
BINDING_STATES = [('new', 'Awaiting scan'), ('pending', 'Awaiting confirmation'),
                  ('confirmed', 'Confirmed'), ('revoked', 'Revoked')]


class WechatBinding(models.Model):
    _name = 'qing.wechat.binding'
    _description = 'WeChat Notification Binding'
    _order = 'id desc'

    _scene_unique = models.Constraint('unique(scene)', 'This QR code exists already.')
    _follower_confirmed = models.UniqueIndex(
        "(follower_id) WHERE state = 'confirmed'", 'This follower is already bound.')
    _user_confirmed = models.UniqueIndex(
        "(account_id, user_id) WHERE state = 'confirmed' AND user_id IS NOT NULL",
        'This user already has a binding on the Official Account.')

    @api.model
    def _new_invitation(self, account, partner, user=None):
        if not account.active:
            raise UserError(self.env._('This Official Account is disabled.'))
        scene = 'qing-' + secrets.token_urlsafe(24)
        api_client = account._api()
        try:
            qr = api_client.call(api_client.client.qrcode.create, {
                'expire_seconds': 600, 'action_name': 'QR_STR_SCENE',
                'action_info': {'scene': {'scene_str': scene}},
            })
        except WechatError as exc:
            raise account._error(exc) from exc
        ticket = qr.get('ticket')
        if not ticket:
            raise UserError(self.env._('WeChat did not issue a binding QR code.'))
        return self.sudo().create({
            'account_id': account.id, 'partner_id': partner.id,
            'user_id': user.id if user else False, 'scene': scene,
            'expires_at': fields.Datetime.now() + timedelta(minutes=10),
            'qr_url': api_client.client.qrcode.get_url(ticket),
        })

    def _claim(self, follower):
        self.ensure_one()
        self.lock_for_update()
        self.invalidate_recordset()
        if self.state != 'new' or self.expires_at <= fields.Datetime.now() or self.account_id != follower.account_id:
            return False
        self.write({'follower_id': follower.id, 'state': 'pending'})
        return True

    def _confirm(self, user=None):
        self.ensure_one()
        self.lock_for_update()
        self.invalidate_recordset()
        follower = self.follower_id
        if (self.state != 'pending' or self.expires_at <= fields.Datetime.now() or not follower.subscribed
                or self.user_id != (user or self.env['res.users']) or (user and self.partner_id != user.partner_id)):
            raise UserError(self.env._('The binding request is no longer valid.'))
        follower.lock_for_update()
        follower.invalidate_recordset()
        if follower.partner_id and follower.partner_id != self.partner_id:
            raise UserError(self.env._('This WeChat follower already belongs to another contact.'))
        follower.write({'partner_id': self.partner_id, 'notification_blocked': False})
        self.write({'state': 'confirmed', 'consented_at': fields.Datetime.now()})
        self.env['qing.wechat.scenario']._notify('bound', 'binding-%s' % self.id, self.partner_id,
                                                self.company_id, binding=self)

    def _can_notify(self, scenario):
        return bool(self and self.state == 'confirmed' and self.consented_at and self.follower_id.subscribed
                    and self.follower_id.partner_id == self.partner_id and not self.follower_id.notification_blocked
                    and scenario in dict(SCENARIOS) and scenario not in (self.disabled_scenarios or []))

    account_id = fields.Many2one('qing.wechat.account', required=True, ondelete='cascade')
    company_id = fields.Many2one(related='account_id.company_id', store=True)
    consented_at = fields.Datetime(readonly=True)
    disabled_scenarios = fields.Json(readonly=True)
    expires_at = fields.Datetime(required=True, readonly=True)
    follower_id = fields.Many2one('qing.wechat.follower', ondelete='cascade', readonly=True)
    partner_id = fields.Many2one('res.partner', required=True, ondelete='cascade', readonly=True)
    qr_url = fields.Char(readonly=True)
    scene = fields.Char(groups='base.group_system', copy=False)
    state = fields.Selection(BINDING_STATES, default='new', required=True, readonly=True)
    user_id = fields.Many2one('res.users', ondelete='cascade', readonly=True)

    def action_confirm_sales_invitation(self):
        self.ensure_one()
        self.check_access('read')
        self.partner_id._check_wechat_inviter(self.account_id)
        self.sudo()._confirm()

    def action_revoke(self):
        self.check_access('read')
        if not self.env.user.has_group('qing_wechat.group_manager'):
            raise AccessError(self.env._('Only a WeChat manager can revoke a binding.'))
        self.sudo().write({'state': 'revoked'})
