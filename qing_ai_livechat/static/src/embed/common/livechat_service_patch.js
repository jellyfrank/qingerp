import { LivechatService } from "@im_livechat/embed/common/livechat_service";

import { patch } from "@web/core/utils/patch";

patch(LivechatService.prototype, {
    /** Qing AI agent of the matching rule, unless the rule uses a scripted chatbot. */
    get qingAiAgentId() {
        const rule = this.store.livechat_rule;
        return !rule?.chatbot_script_id && rule?.qing_ai_agent_id ? rule.qing_ai_agent_id : false;
    },

    /**
     * Start AI chats on the server right away so the visitor sees the agent's welcome
     * message and the AI notice before writing.
     */
    async open(options = {}) {
        if (!this.qingAiAgentId) {
            return super.open(options);
        }
        const channel = await this._createChannel({ persist: true, options: { ...options, persist: true } });
        if (!channel) {
            return;
        }
        await channel.thread?.fetchNewMessages();
        await channel.openChatWindow({ focus: true });
    },
});
