from odoo import fields, models
from odoo.exceptions import AccessError


class ResPartner(models.Model):
    _inherit = 'res.partner'

    def _compute_wechat_followers(self):
        counts = dict(self.env['qing.wechat.follower']._read_group(
            [('partner_id', 'in', self.ids)], ['partner_id'], ['__count']))
        for partner in self:
            partner.wechat_follower_count = counts.get(partner, 0)

    wechat_follower_count = fields.Integer(compute='_compute_wechat_followers', groups='qing_wechat.group_user')

    def action_wechat_followers(self):
        self.ensure_one()
        self.check_access('read')
        followers = self.env['qing.wechat.follower'].search([('partner_id', '=', self.id)], limit=2)
        if len(followers) == 1:
            return followers.action_open_discuss()
        action = self.env['ir.actions.act_window']._for_xml_id('qing_wechat.action_followers')
        action['domain'] = [('partner_id', '=', self.id)]
        return action

    def _check_wechat_inviter(self, account=None):
        self.ensure_one()
        self.check_access('write')
        agent = self.env.user
        if not agent.has_group('qing_wechat.group_manager') and not (
                agent.has_group('qing_wechat.group_user') and agent in (self.user_id | self.commercial_partner_id.user_id)):
            raise AccessError(self.env._('Only the contact’s salesperson or a WeChat manager can issue invitations.'))
        if account and account.company_id not in self.env.companies:
            raise AccessError(self.env._('Choose an Official Account in your current companies.'))

    def action_wechat_invite(self):
        self._check_wechat_inviter()
        return {
            'type': 'ir.actions.act_window', 'res_model': 'qing.wechat.invite', 'view_mode': 'form',
            'target': 'new', 'context': {'default_partner_id': self.id},
        }

    def write(self, vals):
        result = super().write(vals)
        if 'user_id' in vals:
            domain = [('partner_id.commercial_partner_id', 'in', self.ids), ('discuss_channel_id', '!=', False)]
            self.env['qing.wechat.follower'].sudo().search(domain)._sync_discuss_members()
        return result
