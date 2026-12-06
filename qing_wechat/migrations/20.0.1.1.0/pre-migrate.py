"""Transfer the existing records before the commercial module drops their declarations."""

NAMES = (
    'action_templates', 'menu_templates', 'view_qing_wechat_template_list', 'view_qing_wechat_template_form',
    'view_ir_actions_server_form', 'cron_fetch_media', 'template_operator', 'template_manager',
    'template_company', 'template_value_system', 'model_qing_wechat_template',
    'model_qing_wechat_template_value',
    'field_qing_wechat_account__service_user_ids', 'field_qing_wechat_account__template_count',
    'field_qing_wechat_follower__service_user_id', 'field_qing_wechat_follower__discuss_channel_id',
    'field_discuss_channel__qing_wechat_follower_id',
    'field_qing_wechat_message__attachment_id', 'field_qing_wechat_message__media_state',
    'field_qing_wechat_message__media_tries',
)


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE ir_model_data
           SET module = 'qing_wechat',
               name = CASE WHEN name = 'view_qing_wechat_message_form'
                           THEN 'view_qing_wechat_message_media_form' ELSE name END
         WHERE module = 'qing_wechat_pro'
           AND (name = ANY(%s) OR name LIKE 'field_qing_wechat_template__%%'
                OR name LIKE 'field_qing_wechat_template_value__%%'
                OR name LIKE 'field_ir_actions_server__qing_wechat_%%'
                OR name LIKE 'selection__qing_wechat_message__media_state__%%'
                OR name = 'selection__qing_wechat_message__msg_type__template'
                OR name = 'selection__ir_actions_server__state__qing_wechat_template')
    """, [list(NAMES) + ['view_qing_wechat_message_form']])

    cr.execute("""
        UPDATE ir_act_server
           SET code = 'model._cron_fetch_community_media()'
         WHERE id IN (
             SELECT cron.ir_actions_server_id
               FROM ir_cron cron
               JOIN ir_model_data data ON data.model = 'ir.cron' AND data.res_id = cron.id
              WHERE data.module = 'qing_wechat' AND data.name = 'cron_fetch_media'
         )
    """)
