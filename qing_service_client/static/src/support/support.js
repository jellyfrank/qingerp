import { Component, onWillStart, proxy, t, useProps } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { ErrorDialog, odooExceptionTitleMap } from "@web/core/errors/error_dialogs";
import { _t } from "@web/core/l10n/translation";
import { rpc } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { session } from "@web/session";
import { user } from "@web/core/user";

function supportRpc(route, params) {
    return rpc("/qing/support/" + route, { ...params, company_id: user.context.allowed_company_ids?.[0] });
}

function requestId() {
    // getRandomValues also works for an internal ERP served over HTTP.
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
    return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

function diagnosis(props, traceback) {
    const frames = (traceback || "").split("\n").slice(0, 150).flatMap((line) => {
        // Exclude exception arguments, query strings, hosts, and source text.
        const asset = line.match(/\/web\/assets\/[\w./-]+\.js:\d+:\d+/);
        const python = line.match(/File "[^"]*\/([\w-]+\/[\w-]+\.py)", line (\d+)/);
        if (asset) {
            return [asset[0]];
        }
        return python ? [python[1] + ":" + python[2]] : [];
    }).slice(0, 35);
    const component = (props.message || "").match(/Cannot find key "[\w.-]+" in the "[\w.-]+" registry/)?.[0];
    const kind = /^[\w.]{1,120}$/.test(props.exceptionName || props.name || "")
        ? props.exceptionName || props.name
        : "";
    return [kind, component, new Date().toISOString(), ...frames].filter(Boolean).join("\n");
}

const STATES = {
    new: _t("New"),
    working: _t("In progress"),
    waiting: _t("Waiting for customer"),
    resolved: _t("Resolved"),
};

function dateLabel(value) {
    return value ? new Date(value).toLocaleString() : "";
}

class SupportReport extends Component {
    static template = "qing_service_client.SupportReport";
    static components = { Dialog };
    props = useProps({
        diagnostic: t.string().optional(),
        onSubmitted: t.function().optional(),
        close: t.function(),
    });

    setup() {
        this.requestId = requestId();
        this.dateLabel = dateLabel;
        this.versionLabel = session.qing_support_version;
        this.state = proxy({
            includeVersion: true,
            description: "", contact: "", diagnostic: this.props.diagnostic || "",
            busy: false, error: false, receipt: null,
        });
    }

    async submit() {
        if (this.state.busy || !this.state.description.trim()) {
            return;
        }
        this.state.busy = true;
        this.state.error = false;
        try {
            this.state.receipt = await supportRpc("submit", {
                request_uid: this.requestId,
                description: this.state.description,
                contact_email: this.state.contact,
                diagnostic: this.state.diagnostic,
                include_version: this.state.includeVersion,
            });
            this.props.onSubmitted?.();
        } catch {
            this.state.error = true;
        } finally {
            this.state.busy = false;
        }
    }
}

class SupportTickets extends Component {
    static template = "qing_service_client.SupportTickets";

    setup() {
        this.dialog = useService("dialog");
        this.states = STATES;
        this.dateLabel = dateLabel;
        this.state = proxy({
            tickets: [], cursor: 0, details: null, busy: false, error: "", body: "",
            code: null,
        });
        this.replyId = requestId();
        onWillStart(() => this.loadTickets());
    }

    async fetch(route, params = {}) {
        if (this.state.busy) {
            return null;
        }
        this.state.busy = true;
        this.state.error = "";
        try {
            return await supportRpc(route, params);
        } catch {
            this.state.error = _t("Technical support could not complete the request. Try again.");
            return null;
        } finally {
            this.state.busy = false;
        }
    }

    async loadTickets(more = false) {
        const result = await this.fetch("list", { before_id: more ? this.state.cursor : 0 });
        if (result) {
            this.state.tickets = more ? [...this.state.tickets, ...result.tickets] : result.tickets;
            this.state.cursor = result.before_id;
        }
    }

    async openTicket(number, more = false) {
        const result = await this.fetch("detail", { number, after_id: more ? this.state.details.after_id : 0 });
        if (result) {
            if (more) {
                result.replies = [...this.state.details.replies, ...result.replies];
            }
            this.state.details = result;
        }
    }

    closeTicket() {
        this.state.details = null;
        this.state.body = "";
        this.state.code = null;
        this.replyId = requestId();
    }

    async reply() {
        if (!this.state.body.trim()) {
            return;
        }
        const number = this.state.details.number;
        const result = await this.fetch("reply", { number, request_uid: this.replyId, body: this.state.body });
        if (result) {
            this.state.body = "";
            this.replyId = requestId();
            await this.openTicket(number);
        }
    }

    async portalCode() {
        this.state.code = await this.fetch("portal_code", { number: this.state.details.number });
    }

    newTicket() {
        this.dialog.add(SupportReport, { onSubmitted: () => this.loadTickets() });
    }
}

class MobileSupportMenu extends Component {
    static template = "qing_service_client.MobileSupportMenu";

    setup() {
        this.action = useService("action");
    }

    openTickets() {
        this.action.doAction("qing_service_client.action_support_tickets");
    }
}

registry.category("systray").add("qing_service_client.mobile_support", {
    Component: MobileSupportMenu,
    isDisplayed: () => Boolean(session.qing_technical_support),
}, { sequence: 2 });

registry.category("actions").add("qing_service_client.support_tickets", SupportTickets);
registry.category("user_menuitems").add("qing_technical_support", (env) => ({
    type: "item",
    id: "qing_technical_support",
    description: _t("Technical Support"),
    hide: !session.qing_technical_support,
    callback: () => env.services.action.doAction("qing_service_client.action_support_tickets"),
    sequence: 21,
}));

patch(ErrorDialog.prototype, {
    setup() {
        super.setup(...arguments);
        this.supportDialog = useService("dialog");
    },

    get canReportTechnicalError() {
        return Boolean(session.qing_technical_support &&
            (this.traceback || this.props.traceback) &&
            this.props.type !== "network" &&
            !odooExceptionTitleMap.has(this.props.exceptionName));
    },

    reportTechnicalError() {
        this.supportDialog.add(SupportReport, {
            diagnostic: diagnosis(this.props, this.traceback || this.props.traceback),
        });
    },
});
