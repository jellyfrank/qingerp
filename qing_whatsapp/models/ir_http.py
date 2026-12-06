from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def session_info(self):
        result = super().session_info()
        if self.env.user._is_internal():
            # Phone fields show their WhatsApp button only to people who can send from an account.
            accounts = self.env['qing.whatsapp.account']._operated_by_user(all_companies=True)
            result['qing_whatsapp'] = bool(accounts)
        return result
