from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def session_info(self):
        info = super().session_info()
        parameters = self.env['ir.config_parameter'].sudo()
        info['qing_technical_support'] = self.env.user._is_internal() and not parameters.get_bool(
            'database.is_neutralized', default=False,
        )
        if info['qing_technical_support']:
            metadata = parameters._qing_product_metadata()
            info['qing_support_version'] = ' / '.join(value for value in (
                metadata.get('client_version'), metadata.get('enterprise_version'),
            ) if value)
        return info
