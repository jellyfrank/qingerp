import { DiscussChannel } from "@mail/discuss/core/common/discuss_channel_model";

import { patch } from "@web/core/utils/patch";

patch(DiscussChannel.prototype, {
    /** The AI agent posts its own welcome and AI notice, so skip the channel's generic greeting. */
    get hasWelcomeMessage() {
        const livechat = this.store.env.services["im_livechat.livechat"];
        return !livechat?.qingAiAgentId && super.hasWelcomeMessage;
    },
});
