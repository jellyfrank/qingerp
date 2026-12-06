from odoo import api, models
from odoo.exceptions import AccessError


class DiscussChannelMember(models.Model):
    _inherit = 'discuss.channel.member'

    @api.constrains('channel_id', 'partner_id', 'guest_id')
    def _check_qing_wechat_members(self):
        for member in self.sudo():
            follower = member.channel_id.qing_wechat_follower_id
            if follower and (member.guest_id or member.partner_id not in (follower._service_users() | follower._company_managers()).partner_id):
                raise AccessError(self.env._('Only the agents of this follower may join its WeChat chat.'))
