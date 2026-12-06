from uuid import uuid4

from markupsafe import escape

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import file_open, html2plaintext
from odoo.tools.binary import BinaryBytes

from ..services import messaging

MAX_TEXT_BYTES = 2048


class DiscussChannel(models.Model):
    _inherit = 'discuss.channel'

    _qing_wechat_follower_unique = models.Constraint('unique(qing_wechat_follower_id)', 'This follower already has a chat.')

    @api.model
    def _qing_wechat_avatar(self):
        """The WeChat mark, so follower chats are recognisable in Discuss."""
        with file_open('qing_wechat/static/description/images/wechat-logo.png', 'rb') as icon_file:
            return BinaryBytes(icon_file.read())

    def _qing_wechat_post_inbound(self, message):
        """Mirror a received WeChat message into the chat without sending it back."""
        self.ensure_one()
        follower = message.follower_id
        labels = dict(message._fields['msg_type']._description_selection(self.env))
        body = message.content or ''
        if message.media_state == 'failed':
            body = '[%s] %s' % (labels.get(message.msg_type), self.env._('The file is no longer available in WeChat.'))
        elif message.msg_type not in ('text', 'link', 'location') and not message.attachment_id:
            body = '[%s] %s' % (labels.get(message.msg_type), body)
        author = follower.partner_id
        if not author:
            body = '%s: %s' % (follower.display_name, body)
        return super(DiscussChannel, self.sudo()).message_post(
            body=escape(body.strip()), message_type='comment', subtype_xmlid='mail.mt_comment', author_id=author.id or False,
            attachment_ids=message.attachment_id.ids)

    def _qing_wechat_send(self, follower, text, attachments):
        """Deliver an agent's message: the text first, then each file as WeChat media."""
        Message = self.env['qing.wechat.message']
        files = []
        for attachment in attachments:
            kind = messaging.media_kind(attachment.name, attachment.mimetype)
            raw = attachment.sudo().raw.content
            if not kind:
                raise UserError(self.env._('WeChat chats accept images, voice (mp3, amr) and video (mp4); "%s" cannot be sent.',
                                           attachment.name))
            if not messaging.media_size_ok(kind, raw):
                raise UserError(self.env._('"%(name)s" is larger than WeChat accepts (%(size)s MB at most).',
                                           name=attachment.name, size=messaging.MEDIA_FORMATS[kind][1] // messaging.MB))
            files.append((attachment, kind, raw))
        follower._reserve_replies(bool(text) + len(files))
        if text:
            Message._enqueue(follower, 'text', uuid4().hex, text)
        for attachment, kind, _raw in files:
            Message._enqueue(follower, kind, uuid4().hex, attachment.name, attachment=attachment)

    def _message_update_content(self, message, /, **kwargs):
        if self.sudo().qing_wechat_follower_id:
            raise UserError(self.env._('WeChat messages cannot be edited or deleted here. Send a correction instead.'))
        return super()._message_update_content(message, **kwargs)

    def _store_channel_fields(self, res):
        super()._store_channel_fields(res)
        res.attr('qing_wechat_follower_id', lambda channel: channel.qing_wechat_follower_id.id or False)
        res.attr('qing_wechat_remaining', lambda channel: channel.qing_wechat_follower_id.service_remaining or 0)
        res.attr('qing_wechat_until', lambda channel: fields.Datetime.to_string(
            channel.qing_wechat_follower_id.service_until))

    def _qing_wechat_report_send_state(self, message):
        body = self.env._('WeChat message %(number)s: %(state)s. Check the follower’s message list.',
                          number=message.id, state=dict(message._fields['state']._description_selection(self.env))[message.state])
        return super(DiscussChannel, self.sudo()).message_post(
            body=escape(body), message_type='notification', subtype_xmlid='mail.mt_note')

    qing_wechat_follower_id = fields.Many2one('qing.wechat.follower', string='WeChat follower', copy=False, index=True,
                                              ondelete='restrict')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(vals.get('qing_wechat_follower_id') for vals in vals_list):
            raise AccessError(self.env._('Open WeChat chats from the follower.'))
        return super().create(vals_list)

    def message_post(self, *, message_type='notification', **kwargs):
        self.ensure_one()
        follower = self.sudo().qing_wechat_follower_id
        if (not follower or message_type != 'comment'
                or self.env['qing.wechat.message']._legacy_pro_dispatch()):
            return super().message_post(message_type=message_type, **kwargs)
        self.qing_wechat_follower_id._check_agent()
        subtype_id = kwargs.get('subtype_id')
        if kwargs.get('subtype_xmlid') == 'mail.mt_note' or subtype_id == self.env.ref('mail.mt_note').id:
            return super().message_post(message_type=message_type, **kwargs)
        if kwargs.get('attachments'):
            raise UserError(self.env._('Attach files with the paperclip to send them to WeChat.'))
        attachments = self.env['ir.attachment'].browse(kwargs.get('attachment_ids') or []).exists()
        attachments.check_access('read')
        text = html2plaintext(str(kwargs.get('body') or '')).strip()
        if not text and not attachments:
            raise UserError(self.env._('Write a message first.'))
        if len(text.encode()) > MAX_TEXT_BYTES:
            raise UserError(self.env._('The message is too long for WeChat (2048 bytes at most).'))
        if not follower.can_reply:
            raise UserError(self.env._('WeChat only accepts messages within 48 hours of the follower\'s last action.'))
        self._qing_wechat_send(self.qing_wechat_follower_id, text, attachments)
        return super().message_post(message_type=message_type, **kwargs)

    def write(self, vals):
        if not self.env.su and ('qing_wechat_follower_id' in vals or (
                self.sudo().qing_wechat_follower_id and set(vals) & {'parent_channel_id', 'group_ids', 'group_public_id'})):
            raise AccessError(self.env._('WeChat chat access is managed by the follower\'s agents.'))
        return super().write(vals)
