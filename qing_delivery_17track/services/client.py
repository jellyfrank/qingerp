"""HTTP client for the 17TRACK tracking API. No Odoo imports: usable and testable on its own."""
import csv
import hashlib
import hmac
import io
import logging
import threading
import time
from datetime import datetime, timezone

import requests

_logger = logging.getLogger(__name__)

API_URL = 'https://api.17track.net/track/v2.4'
PARAMETERS_URL = 'https://res.17track.net/asset/carrier/info/additional_parameters.csv'
TRACKING_PAGE_URL = 'https://t.17track.net/en#nums=%s'

BATCH_LIMIT = 40
MAX_RETRIES = 3
MAX_RETRY_DELAY = 5.0
PARAMETERS_RETRY_DELAY = 60 * 60
PARAMETERS_TTL = 24 * 60 * 60
# 17TRACK allows 3 requests per second for one key.
REQUEST_INTERVAL = 0.35
RETRY_STATUS_CODES = {429, 500, 502, 503, 504}
TIMEOUT = 30

ERROR_ALREADY_REGISTERED = -18019901
ERROR_NOT_REGISTERED = -18019902
ERROR_NO_TRACKING_INFO = -18019909

# Additional parameter names published by 17TRACK -> register fields of API v2.4.
PARAMETER_FIELDS = {
    'cpf_or_cnpj': 'cpf_or_cnpj',
    'destination_country': 'destination_country',
    'phone_number': 'phone_number',
    'phone_number_last_4': 'phone_number_last_4',
    'postal_code': 'destination_postal_code',
    'ship_date': 'ship_date',
}
# Used until the published parameter list has been downloaded once.
FALLBACK_PARAMETERS = {
    '190766': [{'parameter': 'phone_number_last_4', 'required': True}],
}

_parameters_cache = {'loaded_at': 0.0, 'retry_at': 0.0, 'values': None}
_parameters_lock = threading.Lock()
_request_lock = threading.Lock()
_last_request = {}


class Track17Error(Exception):
    """The 17TRACK API could not process a request as a whole."""


def verify_signature(raw_body, signature, token):
    """Check a webhook: 17TRACK signs SHA256 of the raw body, a slash and the API key."""
    if not signature or not token:
        return False
    expected = hashlib.sha256(raw_body + b'/' + token.encode()).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def parse_time(event):
    """Return the UTC time of an event as a naive datetime, or None when the carrier gave no time zone."""
    for key in ('time_utc', 'time_iso'):
        value = (event or {}).get(key)
        if not value:
            continue
        try:
            moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            continue
        if moment.tzinfo:
            return moment.astimezone(timezone.utc).replace(tzinfo=None)
        if key == 'time_utc':
            return moment
    return None


def _raw_time(event):
    raw = (event or {}).get('time_raw') or {}
    return ' '.join(part for part in (raw.get('date'), raw.get('time')) if part)


def _event_values(event):
    moment = parse_time(event)
    return {
        'time': moment.strftime('%Y-%m-%d %H:%M:%S') if moment else False,
        'time_text': _raw_time(event),
        'description': (event.get('description') or '').strip(),
        'location': (event.get('location') or '').strip(),
        'stage': event.get('stage') or '',
    }


def parse_track_info(item):
    """Normalize one accepted item of ``gettrackinfo`` or the data of a webhook."""
    info = item.get('track_info') or {}
    if not info:
        return None
    status = info.get('latest_status') or {}
    milestones = {
        stage.get('key_stage'): parse_time(stage)
        for stage in info.get('milestone') or [] if stage.get('key_stage')
    }
    events = []
    for provider in (info.get('tracking') or {}).get('providers') or []:
        events += [_event_values(event) for event in provider.get('events') or []]
    # Newest first; events without a UTC time keep the order sent by 17TRACK at the end.
    events.sort(key=lambda event: event['time'] or '', reverse=True)
    latest = info.get('latest_event') or {}
    return {
        'number': item.get('number'),
        'carrier': item.get('carrier'),
        'status': status.get('status') or '',
        'sub_status': status.get('sub_status') or '',
        'latest': _event_values(latest) if latest else False,
        'picked_up': milestones.get('PickedUp'),
        'delivered': milestones.get('Delivered'),
        'events': events,
    }


def _download_parameters():
    response = requests.get(PARAMETERS_URL, timeout=TIMEOUT)
    response.raise_for_status()
    reader = csv.DictReader(io.StringIO(response.content.decode('utf-8-sig')))
    names = reader.fieldnames or []
    code_key = next((name for name in names if 'Carrier Code' in name), None)
    parameter_key = next((name for name in names if 'Parameter' in name), None)
    required_key = next((name for name in names if 'Require' in name), None)
    if not (code_key and parameter_key and required_key):
        raise ValueError('unexpected columns in the 17TRACK additional parameter list')
    values = {}
    for row in reader:
        code = (row.get(code_key) or '').strip()
        parameter = (row.get(parameter_key) or '').strip()
        if code and parameter:
            values.setdefault(code, []).append({
                'parameter': parameter,
                'required': (row.get(required_key) or '').strip().lower() == 'yes',
            })
    return values


def additional_parameters(carrier_code):
    """Return the extra register parameters a carrier accepts: ``[{'parameter', 'required'}]``."""
    if not carrier_code:
        return []
    with _parameters_lock:
        now = time.time()
        expired = now - _parameters_cache['loaded_at'] > PARAMETERS_TTL
        if (_parameters_cache['values'] is None or expired) and now >= _parameters_cache['retry_at']:
            try:
                _parameters_cache.update(values=_download_parameters(), loaded_at=now)
            except Exception as error:  # noqa: BLE001 - a public file; any failure falls back
                _logger.warning('17TRACK additional parameter list unavailable: %s', error)
                _parameters_cache['retry_at'] = now + PARAMETERS_RETRY_DELAY
        values = _parameters_cache['values']
    if values is None:
        values = FALLBACK_PARAMETERS
    return values.get(str(carrier_code), [])


class Track17Client:
    def __init__(self, token):
        self.token = token

    def _throttle(self):
        with _request_lock:
            wait = REQUEST_INTERVAL - (time.monotonic() - _last_request.get(self.token, 0.0))
            if wait > 0:
                time.sleep(wait)
            _last_request[self.token] = time.monotonic()

    def _retry_delay(self, response, attempt):
        try:
            delay = float(response.headers.get('Retry-After'))
        except (AttributeError, TypeError, ValueError):
            delay = 0.5 * (attempt + 1)
        return min(max(delay, REQUEST_INTERVAL), MAX_RETRY_DELAY)

    def _post(self, operation, payload):
        """Call one operation and return its ``data`` dict.

        Raises Track17Error when the request fails as a whole. Messages never contain the key.
        """
        url = f'{API_URL}/{operation}'
        headers = {'17token': self.token, 'Content-Type': 'application/json'}
        response = None
        for attempt in range(MAX_RETRIES + 1):
            self._throttle()
            try:
                response = requests.post(url, json=payload, headers=headers, timeout=TIMEOUT)
            except requests.RequestException as error:
                if attempt == MAX_RETRIES:
                    raise Track17Error(f'{operation}: {type(error).__name__}') from None
                time.sleep(self._retry_delay(None, attempt))
                continue
            if response.status_code not in RETRY_STATUS_CODES or attempt == MAX_RETRIES:
                break
            time.sleep(self._retry_delay(response, attempt))
        try:
            body = response.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise Track17Error(f'{operation}: HTTP {response.status_code}, unreadable response')
        data = body.get('data') if isinstance(body.get('data'), dict) else {}
        if body.get('code') not in (0, None) and not (data.get('accepted') or data.get('rejected')):
            errors = data.get('errors') or []
            message = '; '.join(str(error.get('message') or error.get('code')) for error in errors if error)
            raise Track17Error(f"{operation}: {message or body.get('code')}")
        if not response.ok and not data:
            raise Track17Error(f'{operation}: HTTP {response.status_code}')
        return data

    def _batch(self, operation, items):
        if len(items) > BATCH_LIMIT:
            raise ValueError(f'17TRACK accepts at most {BATCH_LIMIT} numbers per request')
        data = self._post(operation, items)
        return data.get('accepted') or [], data.get('rejected') or []

    def register(self, items):
        return self._batch('register', items)

    def get_track_info(self, items):
        return self._batch('gettrackinfo', items)

    def delete(self, items):
        return self._batch('deletetrack', items)

    def get_quota(self):
        return self._post('getquota', None)
