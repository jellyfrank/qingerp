import { PriceHistoryWidget, PRICE_HISTORY_FIELD_DEPENDENCIES } from "@qing_base/js/price_history";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";

class PurchaseHistoryWidget extends PriceHistoryWidget {
    static lineModel = "purchase.order.line";
    static orderModel = "purchase.order";
    static historyMethod = "qing_get_purchase_history";

    get label() {
        return _t("Purchase RFQ History");
    }

    get emptyMessage() {
        return _t("No other RFQs or purchase orders match this vendor, product, company and currency.");
    }
}

registry.category("view_widgets").add("qing_purchase_history", {
    component: PurchaseHistoryWidget,
    fieldDependencies: PRICE_HISTORY_FIELD_DEPENDENCIES,
    listViewWidth: [36],
});
