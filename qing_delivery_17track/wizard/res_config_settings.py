from odoo import api, fields, models
from odoo.exceptions import UserError

from ..models.delivery_tracking import NOTIFY_GROUP_PARAMETER, TOKEN_PARAMETER
from ..services.client import Track17Client, Track17Error


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    @api.depends('company_id')
    def _compute_track17_webhook_url(self):
        for settings in self:
            settings.track17_webhook_url = f'{settings.get_base_url()}/qing_delivery_17track/webhook'

    track17_notify_group_id = fields.Many2one(
        'res.groups', string='17TRACK Alert Group', config_parameter=NOTIFY_GROUP_PARAMETER,
        help='Users of this group are told once when a tracking number stops synchronizing.',
    )
    track17_token = fields.Char(string='17TRACK API Key', config_parameter=TOKEN_PARAMETER)
    track17_webhook_url = fields.Char(string='17TRACK Webhook URL', compute='_compute_track17_webhook_url')

    def action_track17_test(self):
        """Check the entered key by reading the remaining quota of the 17TRACK account."""
        self.ensure_one()
        token = (self.track17_token or '').strip()
        if not token:
            raise UserError(self.env._('Enter the 17TRACK API key first.'))
        try:
            quota = Track17Client(token).get_quota()
        except Track17Error as error:
            raise UserError(self.env._('17TRACK rejected the request: %s', error)) from None
        return self._qing_notify(
            self.env._(
                '17TRACK connection works. Remaining quota: %(remaining)s of %(total)s.',
                remaining=quota.get('quota_remain', '?'), total=quota.get('quota_total', '?'),
            ),
            notification_type='success',
        )
