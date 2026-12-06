"""Customer service and template operations for WeChat Official Accounts."""
import re
from urllib.parse import urlsplit

import requests

from .official_api import TIMEOUT, WechatError

TEMPLATE_KEY = re.compile(r'\{\{\s*([A-Za-z0-9_]+)\.DATA\s*\}\}')
MB = 1024 * 1024
# File formats and sizes WeChat accepts, per media type (permanent and temporary media alike).
MEDIA_FORMATS = {
    'image': ({'jpg', 'jpeg', 'png', 'gif', 'bmp'}, 10 * MB),
    'voice': ({'mp3', 'amr'}, 2 * MB),
    'video': ({'mp4'}, 10 * MB),
}
MAX_DOWNLOAD_BYTES = 20 * MB
MEDIA_HOSTS = ('.qq.com', '.qpic.cn')

def template_keys(content):
    """Keys of a template body in order of appearance, without duplicates."""
    keys = []
    for key in TEMPLATE_KEY.findall(content or ''):
        if key not in keys:
            keys.append(key)
    return keys


def media_kind(filename, mimetype=''):
    """WeChat media type of a file (``image``, ``voice`` or ``video``), or ``None``."""
    extension = (filename or '').rsplit('.', 1)[-1].lower() if '.' in (filename or '') else ''
    for kind, (extensions, _limit) in MEDIA_FORMATS.items():
        if extension in extensions:
            return kind
    if (mimetype or '').startswith('image/') and mimetype.split('/')[1] in MEDIA_FORMATS['image'][0]:
        return 'image'
    return None


def media_size_ok(kind, raw):
    return len(raw or b'') <= MEDIA_FORMATS[kind][1]


def list_templates(api):
    return api.call(api.client.template.get_all_private_template).get('template_list') or []


def send_template(api, openid, template_id, data, url=None, client_msg_id=None):
    """Send a template message and return the WeChat message ID."""
    payload = {'touser': openid, 'template_id': template_id, 'data': data, 'client_msg_id': client_msg_id}
    if url:
        payload['url'] = url
    result = api.call(api.client.post, 'message/template/send', data=payload)
    if not result.get('msgid'):
        raise WechatError('missing_msgid')
    return str(result['msgid'])


def upload_temporary(api, kind, filename, raw, mimetype):
    result = api.call(api.client.media.upload, kind, (filename, raw, mimetype))
    if not result.get('media_id'):
        raise WechatError('missing_media_id')
    return result['media_id']


def send_media(api, openid, kind, media_id, title=None):
    if kind == 'image':
        api.call(api.client.message.send_image, openid, media_id)
    elif kind == 'voice':
        api.call(api.client.message.send_voice, openid, media_id)
    else:
        api.call(api.client.message.send_video, openid, media_id, title=title or None)


def download_temporary(api, media_id):
    """Content of a media a follower sent; WeChat keeps it for three days."""
    result = api.call(api.client.media.download, media_id)
    if isinstance(result, dict):
        # Videos come back as a download link.
        url = result.get('video_url') or result.get('down_url') or ''
        host = (urlsplit(url).hostname or '').lower()
        if urlsplit(url).scheme not in ('http', 'https') or not host.endswith(MEDIA_HOSTS):
            raise WechatError('unexpected_url')
        return api.call(_fetch, url)
    return _limited(result.content)


def _fetch(url):
    with requests.get(url, timeout=TIMEOUT, stream=True) as response:
        response.raise_for_status()
        raw = response.raw.read(MAX_DOWNLOAD_BYTES + 1, decode_content=True)
    return _limited(raw)


def _limited(raw):
    if len(raw) > MAX_DOWNLOAD_BYTES:
        raise WechatError('media_too_large')
    return raw
