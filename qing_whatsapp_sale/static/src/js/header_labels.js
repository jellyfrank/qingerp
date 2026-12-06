/** @odoo-module **/
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";

// Inside the "WhatsApp" menu of the quotation header the group already names
// the channel, so its items use these shorter labels (Qing Web UI only).
const labels = registry.category("qing_web_ui.header_button_labels");
labels.add("whatsapp.action_qing_whatsapp", _t("Send quotation"));
labels.add("whatsapp.action_qing_whatsapp_payment_link", _t("Send payment link"));
labels.add("whatsapp.action_qing_conversation", _t("Open chat"));
