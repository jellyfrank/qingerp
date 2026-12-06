from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Give follower chats created before this version the WeChat mark."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    DiscussChannel = env['discuss.channel']
    channels = DiscussChannel.search([('qing_wechat_follower_id', '!=', False)])
    if channels:
        channels.image_128 = DiscussChannel._qing_wechat_avatar()
