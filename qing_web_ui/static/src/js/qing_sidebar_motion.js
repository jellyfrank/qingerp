/** @odoo-module **/

// Folding the sidebar. Its width and the page margin slide (transitions in
// sidebar.scss, switched on by the attribute set here) while the old menu
// layout fades out and the new one fades in. CSS owns every duration; this
// file orders the phases and pins each layout to its own settled width, so
// labels never re-wrap under the moving edge.

const FADE_OUT = "o-qing-sidebar-out";
// Animations stall in a hidden tab; never leave the sidebar half folded.
const PATIENCE = 1500;

const settledWidths = new WeakMap();

function patiently(promise) {
    let timer;
    const patience = new Promise((resolve) => {
        timer = setTimeout(resolve, PATIENCE);
    });
    return Promise.race([promise, patience]).finally(() => clearTimeout(timer));
}

function finished(animations) {
    return patiently(Promise.allSettled(animations.map((animation) => animation.finished)));
}

/** Width the sidebar occupies once a running fold has ended. */
export function qingSidebarSettledWidth(aside = document.querySelector(".o_qing_sidebar")) {
    if (!aside) return 0;
    return settledWidths.get(aside) ?? aside.getBoundingClientRect().width;
}

/**
 * @param {HTMLElement|null} aside
 * @param {Object} steps
 * @param {() => void} steps.apply switches the saved state: the page takes its new width
 * @param {() => Promise<void>} steps.swap draws the new layout, resolved once it is in the DOM
 * @param {() => boolean} [steps.alive] false once the owner is gone
 */
export async function foldQingSidebar(aside, { apply, swap, alive = () => true }) {
    const root = aside?.closest(".o_qing_web_ui");
    if (!root || root.classList.contains("o_qing_ui--reduced-motion")) {
        apply();
        return patiently(swap());
    }
    const clear = () => {
        delete root.dataset.qingSidebarMotion;
        aside.style.removeProperty("--qing-sidebar-from");
        aside.style.removeProperty("--qing-sidebar-to");
        settledWidths.delete(aside);
    };
    try {
        aside.style.setProperty("--qing-sidebar-from", `${aside.clientWidth}px`);
        root.dataset.qingSidebarMotion = "out";
        apply();
        const slide = aside.getAnimations?.().find((animation) => animation.transitionProperty === "width");
        const width = slide ? parseFloat(slide.effect.getKeyframes().at(-1).width) : NaN;
        if (Number.isNaN(width)) {
            // Nothing slides: the sidebar is hidden, or a theme dropped the transition.
            clear();
            return await patiently(swap());
        }
        settledWidths.set(aside, width);
        const frame = aside.offsetWidth - aside.clientWidth;
        aside.style.setProperty("--qing-sidebar-to", `${width - frame}px`);
        const fading = aside.getAnimations({ subtree: true }).filter((animation) => animation.animationName === FADE_OUT);
        await finished(fading);
        if (!alive()) return;
        await patiently(swap());
        if (!alive()) return;
        root.dataset.qingSidebarMotion = "in";
        await finished(aside.getAnimations({ subtree: true }));
    } finally {
        clear();
    }
}
