/** @odoo-module **/

// Only unambiguous, generic commands can lose their visible label. A business
// action such as "Create Invoice" or "Confirm Order" must keep its own text.
// "Cancel" is left out on purpose: in a record header it cancels the business
// document, and a bare cross reads as "close this form".
const COMMON_ACTION_ICONS = new Map([
    ["new", "add"], ["create", "add"], ["新建", "add"], ["创建", "add"],
    ["save", "save"], ["保存", "save"],
    ["discard", "undo"], ["丢弃", "undo"], ["放弃", "undo"],
    ["confirm", "check"], ["确认", "check"],
    ["print", "print"], ["打印", "print"],
    ["preview", "visibility"], ["预览", "visibility"],
    ["send", "send"], ["发送", "send"],
    ["download", "download"], ["下载", "download"],
    ["export", "upload"], ["导出", "upload"],
]);

// Decisive steps keep their words next to the icon: a lone check mark or paper
// plane is too easy to misread on the button a person is meant to press.
const LABELLED_ACTIONS = new Set(["confirm", "确认"]);

function normalize(label) {
    return String(label).trim().toLocaleLowerCase();
}

export function qingHeaderActionIcon(label = "") {
    return COMMON_ACTION_ICONS.get(normalize(label)) || null;
}

/**
 * Whether a header action with a known icon must still show its label.
 * The highlighted (primary) action of a header always does.
 */
export function qingHeaderActionKeepsLabel(label = "", { primary = false } = {}) {
    return primary || LABELLED_ACTIONS.has(normalize(label));
}

export function qingIsPrimaryButtonClass(className = "") {
    return /(^|\s)(btn-primary|oe_highlight)(\s|$)/.test(className || "");
}
