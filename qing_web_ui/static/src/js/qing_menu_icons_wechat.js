/** @odoo-module **/
import { menuIcons } from "./qing_menu_icons";

// Optional WeChat Official Account adapter for the qing_wechat sidebar and the
// commercial qing_wechat_pro additions. The app icon is registered with the
// other apps in qing_menu_icons.js. No business-addon import or dependency.
// Conversations, message records, bindings and scenarios match the WhatsApp
// and SMS sidebars, so the same idea keeps the same icon across channels.
const icons = {
    "qing_wechat.menu_conversations": "chat",
    "qing_wechat.menu_followers": "followers",
    "qing_wechat.menu_messages": "messageStatus",
    "qing_wechat.menu_bindings": "link",
    "qing_wechat.menu_scenarios": "scenario",
    "qing_wechat.menu_configuration": "settings",
    "qing_wechat.menu_reply_rules": "autoReply",
    "qing_wechat.menu_menus": "phoneMenu",
    "qing_wechat.menu_templates": "messageTemplate",
    "qing_wechat.menu_paused_wechat_templates": "templatePaused",
    "qing_wechat.menu_accounts": "key",
    // Template messages lived here before they moved to the community app.
    "qing_wechat_pro.menu_templates": "messageTemplate",
    "qing_wechat_pro.menu_tags": "tags",
    "qing_wechat_pro.menu_content": "folders",
    "qing_wechat_pro.menu_drafts": "article",
    "qing_wechat_pro.menu_broadcasts": "megaphone",
    "qing_wechat_pro.menu_media": "media",
};
for (const [xmlid, icon] of Object.entries(icons)) {
    menuIcons.add(xmlid, icon);
}
