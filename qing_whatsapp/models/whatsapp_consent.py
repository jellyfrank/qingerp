from odoo import _, api, fields, models
from odoo.exceptions import AccessError

CONSENT_STATES = [('granted', 'Granted'), ('revoked', 'Revoked')]
CONSENT_PURPOSES = [('marketing', 'Marketing'), ('service', 'Service notifications')]


class WhatsappConsent(models.Model):
    _name = 'qing.whatsapp.consent'

    _description = 'WhatsApp Consent Evidence'

    _rec_name = 'conversation_id'

    _order = 'id desc'

    @api.depends('conversation_id.display_name')
    @api.depends_context('lang')
    def _compute_display_name(self):
        new_title = self.env._('New Customer Authorization Record')
        for consent in self:
            consent.display_name = consent.conversation_id.display_name if consent._origin else new_title

    @api.model
    def _latest_for(self, conversation, purpose):
        domain = [('conversation_id', '=', conversation.id), ('purpose', '=', purpose)]
        return self.sudo().search(domain, limit=1)

    account_id = fields.Many2one(related='conversation_id.account_id', store=True)

    company_id = fields.Many2one(related='conversation_id.company_id', store=True, index=True)

    conversation_id = fields.Many2one('qing.whatsapp.conversation', required=True, ondelete='restrict')

    evidence = fields.Char(required=True)

    purpose = fields.Selection(CONSENT_PURPOSES, required=True, default='marketing')

    state = fields.Selection(CONSENT_STATES, required=True)

    def write(self, vals):
        raise AccessError(_('Consent evidence is append-only. Record a new decision.'))

    def unlink(self):
        raise AccessError(_('Consent evidence cannot be deleted.'))
