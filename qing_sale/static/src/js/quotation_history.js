import { PriceHistoryWidget, PRICE_HISTORY_FIELD_DEPENDENCIES } from "@qing_base/js/price_history";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";

class QuotationHistoryWidget extends PriceHistoryWidget {
    static lineModel = "sale.order.line";
    static orderModel = "sale.order";
    static historyMethod = "qing_get_quotation_history";

    get label() {
        return _t("Price History");
    }

    get emptyMessage() {
        return _t("No other quotations or sales orders match this customer, product, company and currency.");
    }
}

registry.category("view_widgets").add("qing_quotation_history", {
    component: QuotationHistoryWidget,
    fieldDependencies: PRICE_HISTORY_FIELD_DEPENDENCIES,
    listViewWidth: [36],
});
