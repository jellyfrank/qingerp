from odoo import fields, models


class WechatInvite(models.TransientModel):
    _name = 'qing.wechat.invite'
    _description = 'Generate WeChat Binding QR Code'

    account_id = fields.Many2one('qing.wechat.account', required=True)
    partner_id = fields.Many2one('res.partner', required=True, readonly=True)

    def action_create_invitation(self):
        self.ensure_one()
        self.account_id.check_access('read')
        self.partner_id._check_wechat_inviter(self.account_id)
        binding = self.env['qing.wechat.binding']._new_invitation(self.account_id, self.partner_id)
        return {'type': 'ir.actions.act_window', 'res_model': binding._name,
                'res_id': binding.id, 'view_mode': 'form', 'target': 'new'}
