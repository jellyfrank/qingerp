import { Component, t, useProps } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { deserializeDateTime, formatDate, formatDateTime } from "@web/core/l10n/dates";
import { useChart } from "@web/core/utils/chart_hook";
import { useService } from "@web/core/utils/hooks";
import { formatFloat } from "@web/core/utils/numbers";
import { FormViewDialog } from "@web/views/view_dialogs/form_view_dialog";
import { standardWidgetProps } from "@web/views/widgets/standard_widget_props";

class PriceHistoryDialog extends Component {
    static template = "qing_base.PriceHistoryDialog";
    static components = { Dialog };
    props = useProps({
        history: t.object(),
        orderModel: t.string(),
        title: t.string(),
        emptyMessage: t.string(),
        close: t.function(),
    });
    action = useService("action");
    dialog = useService("dialog");
    chart = useChart(() => this.getChartConfig());

    get chartLabel() {
        return _t("Discounted untaxed unit price (%(currency)s / %(unit)s)", {
            currency: this.props.history.currency,
            unit: this.props.history.unit,
        });
    }

    get points() {
        return this.props.history.rows.filter((row) => row.comparable_price !== null).reverse();
    }

    getChartConfig() {
        const points = this.points;
        return {
            type: "line",
            data: {
                labels: points.map((row) => formatDate(deserializeDateTime(row.date))),
                datasets: [{
                    label: this.chartLabel,
                    data: points.map((row) => row.comparable_price),
                    borderColor: "#326e80",
                    backgroundColor: "#326e80",
                    borderWidth: 2,
                    pointRadius: 3,
                }],
            },
            options: {
                animation: false,
                maintainAspectRatio: false,
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            title: ([point]) => points[point.dataIndex].document,
                            label: (point) => this.price(point.parsed.y),
                        },
                    },
                },
                scales: {
                    x: { ticks: { maxTicksLimit: 8 } },
                    y: { ticks: { callback: (value) => this.price(value) } },
                },
            },
        };
    }

    date(value) {
        return formatDateTime(deserializeDateTime(value));
    }

    price(value) {
        return formatFloat(value, { digits: [16, this.props.history.price_digits] });
    }

    number(value) {
        return formatFloat(value, { minDigits: 1 });
    }

    get openDocumentLabel() {
        return _t("Open Document in New Tab");
    }

    openDocumentInNewTab(orderId) {
        return this.action.doAction({
            type: "ir.actions.act_window",
            res_model: this.props.orderModel,
            res_id: orderId,
            views: [[false, "form"]],
        }, { newWindow: true });
    }

    openDocument(orderId) {
        this.dialog.add(FormViewDialog, {
            title: _t("Source Document"),
            resModel: this.props.orderModel,
            resId: orderId,
            readonly: true,
            preventEdit: true,
            canExpand: false,
        });
    }
}

export class PriceHistoryWidget extends Component {
    static template = "qing_base.PriceHistoryWidget";
    props = useProps(standardWidgetProps);
    orm = useService("orm");
    dialog = useService("dialog");

    get order() {
        return this.props.record.model.root;
    }

    get canOpen() {
        const line = this.props.record.data;
        const order = this.order.data;
        return line.product_id?.id && !line.display_type && !line.is_downpayment &&
            order.partner_id?.id && order.company_id?.id && order.currency_id?.id;
    }

    onKeydown(event) {
        if (event.key !== "Enter" && event.key !== " ") {
            return;
        }
        event.preventDefault();
        event.stopPropagation();
        if (!event.repeat) {
            return this.open();
        }
    }

    async open() {
        const order = this.order;
        const history = await this.orm.call(this.constructor.lineModel, this.constructor.historyMethod, [
            order.data.partner_id.id,
            this.props.record.data.product_id.id,
            order.data.company_id.id,
            order.data.currency_id.id,
            order.resId || false,
        ], { context: order.context });
        this.dialog.add(PriceHistoryDialog, {
            history,
            orderModel: this.constructor.orderModel,
            title: this.label,
            emptyMessage: this.emptyMessage,
        });
    }
}

export const PRICE_HISTORY_FIELD_DEPENDENCIES = [
    { name: "product_id", type: "many2one" },
    { name: "display_type", type: "selection" },
    { name: "is_downpayment", type: "boolean" },
];
