from uuid import uuid4

from odoo import fields, models
from odoo.exceptions import AccessError, ValidationError

MAX_TEXT_BYTES = 2048


class WechatCompose(models.TransientModel):
    _name = 'qing.wechat.compose'

    _description = 'Send WeChat Message'

    content = fields.Text(string='Message', required=True)

    follower_id = fields.Many2one('qing.wechat.follower', required=True, readonly=True, ondelete='cascade')

    def action_send(self):
        self.ensure_one()
        if not self.env.user.has_group('qing_wechat.group_user'):
            raise AccessError(self.env._('WeChat access is unavailable.'))
        follower = self.follower_id
        follower.check_access('read')
        content = (self.content or '').strip()
        if not content:
            raise ValidationError(self.env._('Write a message first.'))
        if len(content.encode()) > MAX_TEXT_BYTES:
            raise ValidationError(self.env._('The message is too long for WeChat (2048 bytes at most).'))
        follower._reserve_replies(1)
        self.env['qing.wechat.message']._enqueue(follower, 'text', uuid4().hex, content)
        return self._qing_notify(self.env._('Message queued.'), notification_type='success',
                                 next_action={'type': 'ir.actions.act_window_close'})
