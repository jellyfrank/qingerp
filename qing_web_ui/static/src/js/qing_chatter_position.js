/** @odoo-module **/
import "@mail/chatter/web/form_renderer";
import { onWillUnmount } from "@odoo/owl";
import { SIZES } from "@web/core/ui/ui_utils";
import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";
import { FormRenderer } from "@web/views/form/form_renderer";
import { render } from "@web/owl2/utils";
import { qingSidebarSettledWidth } from "./qing_sidebar_motion";

// Native "auto" puts the chatter beside the sheet from the XXL viewport on,
// assuming the whole window is content. The Qing sidebar already takes part of
// that width, so the sheet would shrink below what its groups and order lines
// need (customer names truncate, line tables scroll sideways). Keep the chatter
// below the sheet until the content area itself leaves the sheet this room.
export const QING_SIDE_CHATTER_MIN_CONTENT = 1376;
const LAYOUT_EVENT = "qing-web-ui:chatter-room-changed";

function chatterPosition() {
    return window.qingWebUi?.getPreferences().chatterPosition || "auto";
}

function contentWidth() {
    // While the sidebar folds, decide with the width it is heading to.
    return window.innerWidth - qingSidebarSettledWidth();
}

// "right" widens the native side-chatter range (XXL only) down to XL.
export function qingForcesSideChatter(env, size) {
    return !env.inDialog && chatterPosition() === "right" && size === SIZES.XL;
}

export function qingKeepsChatterBelow(env, size) {
    return !env.inDialog && chatterPosition() === "auto" && size === SIZES.XXL
        && contentWidth() < QING_SIDE_CHATTER_MIN_CONTENT;
}

// Resizing within XXL or folding the sidebar changes the room without changing
// the UI size, so tell mounted forms when the answer flips.
let hadRoom;
let roomTimer;
function checkChatterRoom() {
    const hasRoom = contentWidth() >= QING_SIDE_CHATTER_MIN_CONTENT;
    if (hadRoom !== undefined && hasRoom !== hadRoom) {
        window.dispatchEvent(new CustomEvent(LAYOUT_EVENT));
    }
    hadRoom = hasRoom;
}
function scheduleRoomCheck(delay) {
    clearTimeout(roomTimer);
    roomTimer = setTimeout(checkChatterRoom, delay);
}
window.addEventListener("resize", () => scheduleRoomCheck(120));
// The sidebar animates its width after a preference change.
window.addEventListener("qing-web-ui:preferences-changed", () => scheduleRoomCheck(320));

function rerenderOnLayoutChange(component) {
    const update = () => render(component);
    window.addEventListener("qing-web-ui:preferences-changed", update);
    window.addEventListener(LAYOUT_EVENT, update);
    onWillUnmount(() => {
        window.removeEventListener("qing-web-ui:preferences-changed", update);
        window.removeEventListener(LAYOUT_EVENT, update);
    });
}

patch(FormController.prototype, {
    setup() {
        super.setup(...arguments);
        rerenderOnLayoutChange(this);
    },
    get className() {
        const result = super.className;
        if (qingForcesSideChatter(this.env, this.ui.size)) {
            // Native row layout that hosts an aside chatter.
            result["o_xxl_form_view h-100"] = true;
        } else if (qingKeepsChatterBelow(this.env, this.ui.size)) {
            delete result["o_xxl_form_view h-100"];
            result.o_qing_chatter_below = true;
        }
        return result;
    },
});

patch(FormRenderer.prototype, {
    setup() {
        super.setup(...arguments);
        rerenderOnLayoutChange(this);
    },
    mailLayout(hasAttachmentContainer) {
        const layout = super.mailLayout(hasAttachmentContainer);
        if (this.env.inDialog) return layout;
        if (layout === "SIDE_CHATTER" && chatterPosition() === "bottom") {
            return "BOTTOM_CHATTER";
        }
        if (qingKeepsChatterBelow(this.env, this.uiService.size)) {
            if (layout === "SIDE_CHATTER") return "BOTTOM_CHATTER";
            if (layout === "EXTERNAL_COMBO_XXL") return "EXTERNAL_COMBO";
        }
        if (qingForcesSideChatter(this.env, this.uiService.size)) {
            if (layout === "EXTERNAL_COMBO") return "EXTERNAL_COMBO_XXL";
            // An attachment preview needs the native XXL width; keep it below.
            if (layout === "BOTTOM_CHATTER" && !(hasAttachmentContainer && this.hasFile())) {
                return "SIDE_CHATTER";
            }
        }
        return layout;
    },
});
