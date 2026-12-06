"""Outbound commerce builders for future shop adapters; no sales/payment dependency."""
from urllib.parse import urlparse


def product_message(catalog_id, retailer_id):
    if not catalog_id or not retailer_id:
        raise ValueError('A catalog and retailer product ID are required')
    return {'type': 'product', 'action': {'catalog_id': str(catalog_id),
                                        'product_retailer_id': str(retailer_id)}}


def product_list(catalog_id, title, body, sections):
    if not catalog_id or not title or not body or not sections or len(sections) > 10:
        raise ValueError('Invalid product list')
    if not 1 <= sum(len(s.get('product_items', [])) for s in sections) <= 30:
        raise ValueError('Use 1 to 30 products')
    for section in sections:
        if not section.get('product_items') or any(not p.get('product_retailer_id') for p in section['product_items']):
            raise ValueError('Missing product identifier')
    return {'type': 'product_list', 'header': {'type': 'text', 'text': title},
            'body': {'text': body}, 'action': {'catalog_id': str(catalog_id), 'sections': sections}}


def flow_message(flow_id, token, label, screen, body, data=None):
    if not all([flow_id, token, label, screen, body]):
        raise ValueError('A published Flow, scoped token and starting screen are required')
    return {'type': 'flow', 'body': {'text': body}, 'action': {'name': 'flow', 'parameters': {
        'flow_message_version': '3', 'flow_id': str(flow_id), 'flow_token': token,
        'flow_cta': label, 'flow_action': 'navigate',
        'flow_action_payload': {'screen': screen, 'data': data or {}}}}}


def shop_link(url, body, label):
    parsed = urlparse(url)
    if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('A public HTTPS shop URL is required')
    if not body or len(body) > 1024 or not label or len(label) > 20:
        raise ValueError('Use a body of up to 1024 characters and a label of up to 20')
    return {'type': 'cta_url', 'body': {'text': body},
            'action': {'name': 'cta_url', 'parameters': {'display_text': label, 'url': url}}}


def reply_buttons(body, buttons, footer=None):
    """Interactive reply buttons from (id, title) pairs; a tap returns the ID in an interactive reply."""
    if not body or len(body) > 1024 or not 1 <= len(buttons) <= 3:
        raise ValueError('Use a body of up to 1024 characters and 1 to 3 buttons')
    ids = [button_id for button_id, _title in buttons]
    if (len(set(ids)) != len(ids) or any(not 0 < len(button_id) <= 256 for button_id in ids)
            or any(not 0 < len(title) <= 20 for _id, title in buttons)):
        raise ValueError('Use unique button IDs of up to 256 characters and titles of up to 20')
    payload = {'type': 'button', 'body': {'text': body}, 'action': {'buttons': [
        {'type': 'reply', 'reply': {'id': button_id, 'title': title}} for button_id, title in buttons]}}
    if footer:
        payload['footer'] = {'text': footer[:60]}
    return payload
