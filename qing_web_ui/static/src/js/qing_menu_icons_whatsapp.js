/** @odoo-module **/
import { menuIcons } from "./qing_menu_icons";

// Optional WhatsApp adapter for the qing_whatsapp sidebar. The app icon is
// registered with the other apps in qing_menu_icons.js.
// No business-addon import or dependency.
const icons = {
    menu_contacts: "contact",
    menu_conversations: "chat",
    menu_records: "history",
    menu_messages: "messageStatus",
    menu_commerce: "shoppingBag",
    menu_consents: "consent",
    menu_configuration: "settings",
    menu_accounts: "key",
    menu_templates: "messageTemplate",
    menu_events: "inbox",
};
for (const [name, icon] of Object.entries(icons)) {
    menuIcons.add(`qing_whatsapp.${name}`, icon);
}
menuIcons.add("qing_b2b_whatsapp.menu_whatsapp_orders", "order");
// Commercial B2B ordering links, under Records.
menuIcons.add("qing_b2b_whatsapp.menu_b2b_whatsapp_bindings", "link");
