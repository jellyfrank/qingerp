from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    DiscussChannel = env['discuss.channel']
    whatsapp_channels = DiscussChannel.search([('qing_conversation_id', '!=', False)])
    if whatsapp_channels:
        whatsapp_channels.image_128 = DiscussChannel._qing_whatsapp_avatar()
