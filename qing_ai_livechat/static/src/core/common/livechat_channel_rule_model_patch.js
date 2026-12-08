import { LivechatChannelRule } from "@im_livechat/core/common/livechat_channel_rule_model";

import { patch } from "@web/core/utils/patch";

patch(LivechatChannelRule.prototype, {
    setup() {
        super.setup(...arguments);
        /** @type {number|false|undefined} Qing AI agent answering chats opened by this rule */
        this.qing_ai_agent_id = undefined;
    },
});
