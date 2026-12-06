import { DiscussChannel } from "@mail/discuss/core/common/discuss_channel_model";
import { fields } from "@mail/model/misc";
import { registerThreadAction } from "@mail/core/common/thread_actions";
import { deserializeDateTime, formatDateTime } from "@web/core/l10n/dates";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { patch } from "@web/core/utils/patch";

patch(DiscussChannel.prototype, {
    setup() {
        super.setup(...arguments);
        this.qing_wechat_follower_id = fields.Attr(false);
        this.qing_wechat_remaining = fields.Attr(0);
        this.qing_wechat_until = fields.Attr(false);
    },
    get allowCalls() {
        return !this.qing_wechat_follower_id && super.allowCalls;
    },
    get qingWeChatCanReply() {
        const until = this.qing_wechat_until && deserializeDateTime(this.qing_wechat_until);
        return this.qing_wechat_remaining > 0 && until && until.toMillis() > Date.now();
    },
    get composerHidden() {
        return super.composerHidden || Boolean(this.qing_wechat_follower_id && !this.qingWeChatCanReply);
    },
    get composerHiddenText() {
        if (this.qing_wechat_follower_id && !this.qingWeChatCanReply) {
            return _t("WeChat replies are unavailable. Schedule a follow-up in the chat toolbar.");
        }
        return super.composerHiddenText;
    },
});

registerThreadAction("qing-wechat-reply-window", {
    condition: ({ channel }) => Boolean(channel?.qing_wechat_follower_id && channel.qingWeChatCanReply),
    icon: "schedule",
    name: _t("Estimated replies left"),
    sequence: 14,
    onSelected: ({ channel, store }) => {
        const until = formatDateTime(deserializeDateTime(channel.qing_wechat_until));
        return store.env.services.notification.add(
            _t("%(count)s estimated replies left until %(date)s.", {
                count: channel.qing_wechat_remaining,
                date: until,
            })
        );
    },
});

registerThreadAction("qing-wechat-follow-up", {
    condition: ({ channel }) => Boolean(channel?.qing_wechat_follower_id && !channel.qingWeChatCanReply),
    icon: "event",
    name: _t("Schedule follow-up"),
    sequence: 15,
    onSelected: async ({ channel, store }) => {
        await store.env.services.orm.call("qing.wechat.follower", "action_schedule_reply", [[channel.qing_wechat_follower_id]]);
        store.env.services.notification.add(_t("WeChat follow-up scheduled."));
    },
});

registry.category("actions").add("qing_wechat.open_chat", async (env, action) => {
    const channel = await env.services["mail.store"]["discuss.channel"].getOrFetch(action.params.channel_id);
    channel?.open({ focus: true, bypassCompact: true });
});
