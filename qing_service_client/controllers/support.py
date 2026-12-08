import hashlib
import hmac
import re
from urllib.parse import urlencode, urlsplit, urlunsplit
from uuid import UUID

from odoo import _, http
from odoo.exceptions import AccessError, UserError
from odoo.http import request


PATH = '/api/v1/service/support/tickets'
TICKET_NUMBER = re.compile(r'SUP-[0-9]{7,20}')


def _text(value, maximum, required=False):
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise UserError(_('Check the support form and try again.'))
    return value.strip()


def _uuid(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError) as error:
        raise UserError(_('This support request has an invalid identifier.')) from error


def _ticket_path(number):
    if not isinstance(number, str) or not TICKET_NUMBER.fullmatch(number):
        raise UserError(_('This support ticket number is invalid.'))
    return PATH + '/' + number


def _cursor(value):
    if type(value) is not int or not 0 <= value <= 2147483647:
        raise UserError(_('The support page is invalid.'))
    return value


def _client(company_id=None):
    env = request.env
    if not env.user._is_internal():
        raise AccessError(_('Sign in as an internal user to use technical support.'))
    parameters = env['ir.config_parameter'].sudo()
    if parameters.get_bool('database.is_neutralized', default=False):
        raise UserError(_('Online support is unavailable in a neutralized database.'))
    # Compute the company before elevating access to online service credentials.
    if company_id is None:
        company_id = env.company.id
    if type(company_id) is not int or company_id not in env.user.company_ids.ids:
        raise AccessError(_('You do not have access to this company.'))
    return env['qing.service.instance']._local_instance(), parameters, company_id


def _send(path, method='GET', data=None, *, company_id=None, **query):
    instance, parameters, company_id = _client(company_id)
    secret = parameters.get_str('database.secret').encode()
    actor = {
        'actor_key': hmac.new(secret, f'support:user:{request.env.uid}'.encode(), hashlib.sha256).hexdigest(),
        'company_key': hmac.new(secret, f'support:company:{company_id}'.encode(), hashlib.sha256).hexdigest(),
    }
    return instance._request(path + '?' + urlencode({**actor, **query}), data, method=method,
                             max_body_bytes=98304, max_response_bytes=262144)


class QingSupport(http.Controller):
    @http.route('/qing/support/submit', type='jsonrpc', auth='user', methods=['POST'])
    def submit(self, request_uid, description, contact_email='', diagnostic='', include_version=True, company_id=None):
        parameters = request.env['ir.config_parameter'].sudo()
        metadata = parameters._qing_product_metadata()
        version = ' / '.join(value for value in (
            metadata.get('client_version'), metadata.get('enterprise_version'),
        ) if value)
        return _send(PATH, 'POST', {
            'request_uid': _uuid(request_uid),
            'description': _text(description, 2000, required=True),
            'contact_email': _text(contact_email, 254),
            'diagnostic': _text(diagnostic, 12000),
            'version_label': version[:180] if include_version is True else '',
        }, company_id=company_id)

    @http.route('/qing/support/list', type='jsonrpc', auth='user', methods=['POST'])
    def list_tickets(self, before_id=0, company_id=None):
        return _send(PATH, company_id=company_id, before_id=_cursor(before_id))

    @http.route('/qing/support/detail', type='jsonrpc', auth='user', methods=['POST'])
    def detail(self, number, after_id=0, company_id=None):
        return _send(_ticket_path(number), company_id=company_id, after_id=_cursor(after_id))

    @http.route('/qing/support/reply', type='jsonrpc', auth='user', methods=['POST'])
    def reply(self, number, request_uid, body, company_id=None):
        return _send(_ticket_path(number) + '/replies', 'POST', {
            'request_uid': _uuid(request_uid), 'body': _text(body, 2000, required=True),
        }, company_id=company_id)

    @http.route('/qing/support/portal_code', type='jsonrpc', auth='user', methods=['POST'])
    def portal_code(self, number, company_id=None):
        instance, _parameters, _company_id = _client(company_id)
        result = _send(_ticket_path(number) + '/portal-code', 'POST', company_id=company_id)
        endpoint = urlsplit(instance.endpoint)
        return {'code': result['code'],
                'url': urlunsplit((endpoint.scheme, endpoint.netloc, '/my/support', '', ''))}
