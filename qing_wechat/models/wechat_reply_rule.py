from odoo import api, fields, models
from odoo.exceptions import ValidationError

TRIGGERS = [
    ('subscribe', 'New follower'),
    ('keyword', 'Keyword'),
    ('click', 'Menu click'),
    ('default', 'Any other message'),
]
MATCH_MODES = [
    ('exact', 'Exact'),
    ('contains', 'Contains'),
]
MAX_REPLY_BYTES = 2048


class WechatReplyRule(models.Model):
    _name = 'qing.wechat.reply.rule'

    _description = 'WeChat Automatic Reply'

    _order = 'sequence, id'

    _check_company_auto = True

    @api.constrains('trigger', 'keyword', 'reply_text')
    def _check_rule(self):
        for rule in self:
            if rule.trigger in ('keyword', 'click') and not (rule.keyword or '').strip():
                raise ValidationError(self.env._('Keyword and menu click rules need a keyword.'))
            if len((rule.reply_text or '').encode()) > MAX_REPLY_BYTES:
                raise ValidationError(self.env._('The reply is too long for WeChat (2048 bytes at most).'))

    def _matches(self, text):
        self.ensure_one()
        keyword = (self.keyword or '').strip().lower()
        text = (text or '').strip().lower()
        return text == keyword if self.match_mode == 'exact' else keyword in text

    @api.model
    def _match(self, account, data):
        """Return the first rule answering a callback, or an empty recordset."""
        msg_type, event = data.get('MsgType'), (data.get('Event') or '').lower()
        rules = self.sudo().search([('account_id', '=', account.id)])
        if msg_type == 'event':
            if event == 'subscribe':
                return rules.filtered(lambda rule: rule.trigger == 'subscribe')[:1]
            if event == 'click':
                key = (data.get('EventKey') or '').strip()
                return rules.filtered(lambda rule: rule.trigger == 'click' and rule.keyword.strip() == key)[:1]
            return self.browse()
        if msg_type == 'text':
            keyword_rule = rules.filtered(lambda rule: rule.trigger == 'keyword' and rule._matches(data.get('Content')))[:1]
            if keyword_rule:
                return keyword_rule
        return rules.filtered(lambda rule: rule.trigger == 'default')[:1]

    def _reply_content(self, data):
        """Text sent back to the follower. Extensions may personalise it."""
        self.ensure_one()
        return self.reply_text

    account_id = fields.Many2one('qing.wechat.account', required=True, ondelete='cascade', index=True,
                                 default=lambda self: self.env['qing.wechat.account'].search(
                                     [('company_id', '=', self.env.company.id)], limit=1))

    active = fields.Boolean(default=True)

    company_id = fields.Many2one(related='account_id.company_id', store=True, index=True)

    keyword = fields.Char(help='Text to look for, or the menu key for menu click rules.')

    match_mode = fields.Selection(MATCH_MODES, default='exact', required=True)

    name = fields.Char(required=True)

    reply_text = fields.Text(string='Reply', required=True, translate=False)

    sequence = fields.Integer(default=10)

    trigger = fields.Selection(TRIGGERS, default='keyword', required=True)
