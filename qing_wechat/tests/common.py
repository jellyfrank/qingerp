import base64
import hashlib
import time

from odoo.addons.qing_wechat.controllers.callback import _fields

APP_ID = 'wx0123456789abcdef'
AES_KEY = base64.b64encode(bytes(range(32))).decode().rstrip('=')
ORIGINAL_ID = 'gh_0123456789ab'


def create_account(env, **values):
    return env['qing.wechat.account'].create(dict({
        'name': 'Test Account',
        'app_id': APP_ID,
        'app_secret': 'secret',
        'token': 'Token123',
        'encoding_aes_key': AES_KEY,
    }, **values))


def sha1_signature(*parts):
    return hashlib.sha1(''.join(sorted(str(part) for part in parts)).encode()).hexdigest()


def signed_query(token, **extra):
    timestamp, nonce = str(int(time.time())), 'nonce42'
    query = {'timestamp': timestamp, 'nonce': nonce, 'signature': sha1_signature(token, timestamp, nonce)}
    query.update(extra)
    return query


def parse(xml):
    return _fields(xml)


def text_xml(content, msg_id='1001', sender='oUser1', to=ORIGINAL_ID, msg_type='text', **extra):
    fields = {'ToUserName': to, 'FromUserName': sender, 'CreateTime': str(int(time.time())), 'MsgType': msg_type}
    if msg_type == 'text':
        fields.update(Content=content, MsgId=msg_id)
    fields.update(extra)
    body = ''.join(f'<{key}><![CDATA[{value}]]></{key}>' for key, value in fields.items())
    return f'<xml>{body}</xml>'.encode()
