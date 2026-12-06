import json

from odoo import http
from odoo.http import request

from ..models.delivery_tracking import TOKEN_PARAMETER
from ..services.client import verify_signature

MAX_BYTES = 2 * 1024 * 1024


class Track17Webhook(http.Controller):
    @http.route('/qing_delivery_17track/webhook', type='http', auth='public', methods=['POST'],
                csrf=False, save_session=False)
    def webhook(self):
        """Receive 17TRACK push notifications. Only a valid signature is answered with 200."""
        req = request.httprequest
        if req.content_length and req.content_length > MAX_BYTES:
            return request.make_response('', status=413)
        req.max_content_length = MAX_BYTES
        raw = req.get_data()
        if len(raw) > MAX_BYTES:
            return request.make_response('', status=413)
        token = request.env['ir.config_parameter'].sudo().get_str(TOKEN_PARAMETER).strip()
        if not token:
            return request.make_response('', status=503)
        if not verify_signature(raw, req.headers.get('sign'), token):
            return request.make_response('', status=403)
        try:
            payload = json.loads(raw)
        except ValueError:
            return request.make_response('', status=400)
        if not isinstance(payload, dict) or not isinstance(payload.get('data'), dict):
            return request.make_response('', status=400)
        request.env['qing.delivery.tracking'].sudo()._track17_webhook(payload.get('event'), payload['data'])
        return request.make_response('ok', status=200)
