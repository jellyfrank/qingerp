from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {'lang': 'zh_CN'})
    if not env['res.lang']._lang_get('zh_CN'):
        return

    privilege = env.ref('qing_whatsapp.privilege_whatsapp', raise_if_not_found=False)
    # Preserve custom translations and remove the former shipped label.
    if privilege and privilege.name == '欧姆 WhatsApp':
        privilege.update_field_translations('name', {'zh_CN': False})
