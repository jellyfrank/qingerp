from odoo import fields, models


class WechatTemplateValue(models.Model):
    _name = 'qing.wechat.template.value'

    _description = 'WeChat Template Field Value'

    _order = 'id'

    action_id = fields.Many2one('ir.actions.server', required=True, ondelete='cascade', index=True)

    key = fields.Char(required=True, help='Field name in the template, such as thing1 or amount2.')

    value = fields.Char(help='Text with placeholders, e.g. {{ object.name }}. WeChat keeps 20 characters for most fields.')
