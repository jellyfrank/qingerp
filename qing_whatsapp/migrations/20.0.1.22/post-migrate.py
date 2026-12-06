from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    # Customer messages used to reach the chatter without an author and showed as "Unnamed".
    env = api.Environment(cr, SUPERUSER_ID, {})
    env['qing.whatsapp.conversation'].search([('partner_id', '!=', False)])._attribute_customer_messages()
