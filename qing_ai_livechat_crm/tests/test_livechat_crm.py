from odoo.tests import tagged

from odoo.addons.qing_ai_livechat.tests.common import QingAiLivechatCase


@tagged('post_install', '-at_install')
class TestQingAiLivechatCrm(QingAiLivechatCase):
    def test_contact_details_create_lead(self):
        team = self.env['crm.team'].create({'name': 'Website Sales'})
        self.agent.livechat_crm_team_id = team
        channel = self.start_chat()
        self.say(channel, '转人工')
        self.assertEqual(channel.qing_ai_livechat_state, 'collect')
        self.assertEqual(self.say(channel, '请联系我 13812345678').outcome, 'contact')
        lead = self.env['crm.lead'].search([('origin_channel_id', '=', channel.id)])
        self.assertEqual(len(lead), 1)
        self.assertEqual(lead.phone, '13812345678')
        self.assertEqual(lead.team_id, team)
        self.assertEqual(lead.type, 'lead')
        if 'iap_enrich_done' in lead._fields:
            self.assertTrue(lead.iap_enrich_done)
        self.assertEqual(lead.company_id, channel.qing_ai_livechat_company_id)
        self.assertEqual(channel._qing_ai_livechat_create_lead({'phone': lead.phone}, ''), lead)
        self.assertEqual(self.env['crm.lead'].search_count([('origin_channel_id', '=', channel.id)]), 1)
        self.assertEqual(lead.name, '转人工')
        self.assertIn('13812345678', lead.description)
