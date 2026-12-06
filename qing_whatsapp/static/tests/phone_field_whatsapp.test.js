import { contains as waitFor, defineMailModels, start, startServer } from "@mail/../tests/mail_test_helpers";
import { describe, expect, test } from "@odoo/hoot";
import { queryFirst } from "@odoo/hoot-dom";
import {
    Command,
    contains,
    getService,
    mockService,
    mountView,
    onRpc,
    patchWithCleanup,
    serverState,
} from "@web/../tests/web_test_helpers";
import { session } from "@web/session";

describe.current.tags("desktop");
defineMailModels();

const BUTTON = ".o_field_phone .o_phone_form_link[title='WhatsApp']";

async function mountContact(options = "") {
    const pyEnv = await startServer();
    const partnerId = pyEnv["res.partner"].create({ name: "Costa Norte SL", phone: "+34 611 000 123" });
    await mountView({
        type: "form",
        resModel: "res.partner",
        resId: partnerId,
        arch: `<form><sheet><field name="name"/><field name="phone" widget="phone" ${options}/></sheet></form>`,
    });
    // The buttons of a phone field show while it is hovered or focused.
    await contains(".o_field_phone .o_input").click();
    return partnerId;
}

test("people who can send from an account get a WhatsApp button on phone fields", async () => {
    patchWithCleanup(session, { qing_whatsapp: true });
    await mountContact();
    expect(BUTTON).toHaveCount(1);
    expect(queryFirst(`${BUTTON} i`)).toHaveAttribute("data-icon", "oi_whatsapp");
});

test("other people do not get the button", async () => {
    patchWithCleanup(session, { qing_whatsapp: false });
    await mountContact();
    expect(".o_field_phone .o_phone_form_link").toHaveCount(1);
    expect(BUTTON).toHaveCount(0);
});

test("quick forms can switch the button off", async () => {
    patchWithCleanup(session, { qing_whatsapp: true });
    await mountContact(`options="{'enable_whatsapp': false}"`);
    expect(BUTTON).toHaveCount(0);
});

test("the button asks the server how to reach the customer and runs its answer", async () => {
    patchWithCleanup(session, { qing_whatsapp: true });
    const answer = { type: "ir.actions.client", tag: "qing_whatsapp.open_chat", params: { channel_id: 7, next: false } };
    onRpc("qing.whatsapp.conversation", "action_open_for_record", ({ args }) => {
        expect.step(`ask ${args.join(" ")}`);
        return answer;
    });
    mockService("action", {
        doAction(action) {
            expect.step(`run ${action.tag}`);
        },
    });
    const partnerId = await mountContact();
    await contains(BUTTON).click();
    await expect.waitForSteps([`ask res.partner ${partnerId} phone`, "run qing_whatsapp.open_chat"]);
});

test("the answer opens the conversation's chat window beside the page", async () => {
    const pyEnv = await startServer();
    const channelId = pyEnv["discuss.channel"].create({
        name: "WhatsApp · Costa Norte SL",
        channel_type: "group",
        channel_member_ids: [Command.create({ partner_id: serverState.partnerId })],
    });
    await start();
    await getService("action").doAction({
        type: "ir.actions.client",
        tag: "qing_whatsapp.open_chat",
        params: { channel_id: channelId, next: false },
    });
    await waitFor(".o-mail-ChatWindow", { text: "WhatsApp · Costa Norte SL" });
});
