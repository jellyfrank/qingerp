import { registry } from "@web/core/registry";

/**
 * Opens the chat window of a WhatsApp conversation beside the page the user is on, then runs
 * `params.next`: the template composer outside the 24-hour service window, or the action that
 * closes the composer once its message is queued.
 */
export async function openWhatsappChat(env, action) {
    const { channel_id: channelId, next } = action.params || {};
    if (channelId) {
        const channel = await env.services["mail.store"]["discuss.channel"].getOrFetch(channelId);
        // A composer that follows takes the keyboard focus itself.
        const focus = !next || next.type === "ir.actions.act_window_close";
        channel?.open({ focus, bypassCompact: true });
    }
    return next || undefined;
}

registry.category("actions").add("qing_whatsapp.open_chat", openWhatsappChat);
