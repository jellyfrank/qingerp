/** @odoo-module **/
import { registry } from "@web/core/registry";

// Form header buttons with the class `o_qing_group_whatsapp` share one
// "WhatsApp" menu in the Qing Web UI desktop header. Without Qing Web UI the
// buttons keep their native layout.
registry.category("qing_web_ui.header_button_groups").add("whatsapp", {
    label: "WhatsApp",
    icon: "oi_whatsapp",
});
