/** @odoo-module **/

import { effect, onMounted, onWillUnmount } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { useBus, useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";
import { DailyAssistant } from "@qing_ai/js/daily_assistant";

patch(FormController.prototype, {
    setup() {
        super.setup(...arguments);
        if (this.props.resModel !== "sale.order" || this.env.inDialog) {
            return;
        }
        this.qingAiOverlay = useService("overlay");
        useBus(this.env.bus, "QING_AI:OPEN_RECORD_CHAT", ({ detail }) => {
            const record = this.model.root;
            const controller = this.actionService.currentController;
            if (
                record?.resId && ["draft", "sent"].includes(record.data.state) &&
                controller?.props.type === "form" && controller.props.resModel === "sale.order" &&
                controller.currentState?.resId === record.resId
            ) {
                detail.open = () => this.openQingAiQuotation(record.resId);
            }
        });
        let dispose = () => {};
        onMounted(() => {
            this.qingAiQuotationMounted = true;
            dispose = effect(() => {
                const orderId = this.model.root.resId;
                if (this.qingAiQuotation && this.qingAiQuotation.orderId !== orderId) {
                    this.closeQingAiQuotation();
                }
            });
        });
        onWillUnmount(() => {
            this.qingAiQuotationMounted = false;
            dispose();
            this.closeQingAiQuotation();
        });
    },

    async openQingAiQuotation(orderId) {
        if (this.qingAiQuotation?.orderId === orderId) {
            this.closeQingAiQuotation();
            return true;
        }
        const conversationId = await this.orm.call("qing.ai.conversation", "assistant_open_for_quotation", [orderId]);
        if (!this.qingAiQuotationMounted || this.model.root.resId !== orderId) {
            return true;
        }
        if (!conversationId) {
            return false;
        }
        this.closeQingAiQuotation();
        const remove = this.qingAiOverlay.add(DailyAssistant, {
            compact: true,
            conversationId,
            onClose: () => this.closeQingAiQuotation(),
            onOpenFull: () => {
                this.closeQingAiQuotation();
                this.actionService.doAction({
                    type: "ir.actions.client",
                    name: _t("Daily Assistant"),
                    tag: "qing_ai.daily_assistant",
                    params: { conversation_id: conversationId },
                });
            },
        });
        this.qingAiQuotation = { orderId, remove };
        return true;
    },

    closeQingAiQuotation() {
        if (this.qingAiQuotation) {
            this.qingAiQuotation.remove();
            this.qingAiQuotation = null;
        }
    },
});
