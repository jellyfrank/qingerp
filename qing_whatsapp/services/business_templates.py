ORDER_CONFIRMED = 'qing_sales_order_confirmed'
ORDER_SHIPPED = 'qing_sales_order_shipped'
INVOICE_ISSUED = 'qing_sales_invoice_issued'

BUSINESS_TEMPLATES = {
    'zh_CN': {
        ORDER_CONFIRMED: ('销售订单确认', '您好，{{1}}。我们已确认贵司的销售订单 {{2}}，将按订单约定安排交付。'),
        ORDER_SHIPPED: ('销售订单发货', '您好，{{1}}。贵司销售订单 {{2}} 的货物已发出，请留意收货。'),
        INVOICE_ISSUED: ('客户发票通知', '您好，{{1}}。贵司的客户发票 {{2}} 已开具，请查收随附的 PDF。'),
    },
    'en_US': {
        ORDER_CONFIRMED: ('Sales Order Confirmation', 'Hello {{1}}. We have confirmed your sales order {{2}} and will arrange delivery as agreed.'),
        ORDER_SHIPPED: ('Sales Order Shipment', 'Hello {{1}}. The goods on your sales order {{2}} have been dispatched. Please look out for the delivery.'),
        INVOICE_ISSUED: ('Customer Invoice Notice', 'Hello {{1}}. Your invoice {{2}} has been issued. Please find the PDF attached.'),
    },
}


def business_template_values(language):
    """Build Meta definitions with sample values rather than real customer data."""
    company = '示例采购有限公司' if language == 'zh_CN' else 'Example Purchasing Ltd.'
    for code, (title, text) in BUSINESS_TEMPLATES[language].items():
        components = []
        if code == INVOICE_ISSUED:
            components.append({'type': 'HEADER', 'format': 'DOCUMENT'})
        number = 'INV/2026/00001' if code == INVOICE_ISSUED else 'SO00001'
        components.append({
            'type': 'BODY', 'text': text, 'example': {'body_text': [[company, number]]},
        })
        yield code, title, components
