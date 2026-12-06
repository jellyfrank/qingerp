from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {'lang': 'zh_CN'})
    if not env['res.lang']._lang_get('zh_CN'):
        return

    menu = env.ref('qing_whatsapp.menu_root', raise_if_not_found=False)
    # Module upgrades preserve existing translations. Replace only the former shipped name.
    if menu and menu.name == '欧姆 WhatsApp':
        menu.name = 'WhatsApp'
