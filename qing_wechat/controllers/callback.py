import hmac
import logging
import time
from xml.parsers.expat import ExpatError

import xmltodict
from wechatpy.crypto import WeChatCrypto
from wechatpy.exceptions import InvalidAppIdException, InvalidSignatureException
from wechatpy.replies import TextReply
from wechatpy.utils import check_signature

from odoo import http
from odoo.http import request

_logger = logging.getLogger(__name__)

MAX_BODY_BYTES = 1024 * 1024
REFUSED = (InvalidSignatureException, InvalidAppIdException)


def _fields(xml):
    """Flat ``<xml>`` children of a callback body as a ``dict`` of strings."""
    data = xmltodict.parse(xml, disable_entities=True).get('xml')
    if not isinstance(data, dict):
        raise ValueError('Unexpected root element')
    return {key: value if isinstance(value, str) else '' for key, value in data.items()}


class WechatCallback(http.Controller):

    def _reply(self, body, status=200, content_type='text/plain'):
        return request.make_response(body, status=status, headers=[('Content-Type', f'{content_type}; charset=utf-8')])

    def _decode(self, account, raw, query):
        """Return the callback fields and, in safe mode, the crypto used to answer."""
        data = _fields(raw)
        if 'Encrypt' not in data:
            if account.message_mode == 'safe':
                raise InvalidSignatureException(errmsg='Plain body in safe mode')
            return data, None
        if not account.encoding_aes_key:
            raise InvalidSignatureException(errmsg='Encrypted body without EncodingAESKey')
        crypto = WeChatCrypto(account.token, account.encoding_aes_key, account.app_id)
        decrypted = crypto.decrypt_message(raw, query.get('msg_signature'), query.get('timestamp'), query.get('nonce'))
        return _fields(decrypted), crypto

    def _answer(self, account, data, crypto):
        """Store the message and render the passive reply, if any."""
        Message = request.env['qing.wechat.message']
        message, duplicate = Message._receive(account, data)
        if duplicate:
            content = message.passive_reply
        else:
            rule = request.env['qing.wechat.reply.rule']._match(account, data)
            content = rule._reply_content(data) if rule else False
            if content:
                message.passive_reply = content
                Message._record_outbound(message.follower_id, content, reply_rule=rule)
        if not content:
            return 'success'
        body = TextReply(source=data['ToUserName'], target=data['FromUserName'], content=content).render()
        if not crypto:
            return body
        return crypto.encrypt_message(body, request.params.get('nonce') or '', str(int(time.time())))

    @http.route('/qing_wechat/callback/<string:key>', type='http', auth='public',
                methods=['GET', 'POST'], csrf=False, save_session=False)
    def callback(self, key, **query):
        domain = [('webhook_key', '=', key), ('active', '=', True)]
        account = request.env['qing.wechat.account'].sudo().search(domain, limit=1)
        if not account:
            return self._reply('Unknown account', status=404)
        try:
            check_signature(account.token, query.get('signature') or '', query.get('timestamp') or '',
                            query.get('nonce') or '')
        except InvalidSignatureException:
            return self._reply('Forbidden', status=403)
        if request.httprequest.method == 'GET':
            return self._reply(query.get('echostr', ''))
        if (request.httprequest.content_length or 0) > MAX_BODY_BYTES:
            return self._reply('Too large', status=413)
        raw = request.httprequest.get_data()
        try:
            data, crypto = self._decode(account, raw, query)
        except REFUSED:
            return self._reply('Forbidden', status=403)
        except (ExpatError, KeyError, TypeError, ValueError):
            _logger.info('Unreadable WeChat callback for account %s', account.id)
            return self._reply('Invalid payload', status=400)
        if not data.get('FromUserName') or not data.get('ToUserName'):
            return self._reply('Invalid payload', status=400)
        if account.original_id and not hmac.compare_digest(account.original_id, data['ToUserName']):
            return self._reply('Forbidden', status=403)
        if not account.original_id:
            account.original_id = data['ToUserName']
        body = self._answer(account, data, crypto)
        content_type = 'text/plain' if body == 'success' else 'application/xml'
        return self._reply(body, content_type=content_type)
