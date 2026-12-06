import { t } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { session } from "@web/session";
import { PhoneField, phoneField, phoneFieldProps } from "@web/views/fields/phone/phone_field";

Object.assign(phoneFieldProps, {
    enableWhatsapp: t.boolean().optional(true),
});

patch(PhoneField.prototype, {
    setup() {
        super.setup();
        this.qingWhatsapp = {
            action: useService("action"),
            notification: useService("notification"),
            orm: useService("orm"),
        };
    },
    get actionButtons() {
        const buttons = super.actionButtons;
        // The session flag is set for people who can send from a WhatsApp account.
        if (!session.qing_whatsapp || !this.props.enableWhatsapp || !this.value) {
            return buttons;
        }
        return [
            ...buttons,
            {
                icon: "oi_whatsapp",
                name: _t("WhatsApp"),
                onSelected: () => this.onQingWhatsappClicked(),
            },
        ];
    },
    async onQingWhatsappClicked() {
        const { name, record } = this.props;
        // The server reads the number from the stored record, so a main record is saved first.
        // A line edited inside another record is saved with that record.
        if (record.model.root === record && !(await record.save())) {
            return;
        }
        if (!record.resId) {
            this.qingWhatsapp.notification.add(_t("Save this record before starting a WhatsApp chat."), {
                type: "warning",
            });
            return;
        }
        const action = await this.qingWhatsapp.orm.call(
            "qing.whatsapp.conversation",
            "action_open_for_record",
            [record.resModel, record.resId, name]
        );
        await this.qingWhatsapp.action.doAction(action, { onClose: () => record.load() });
        if (action.params?.reload && !action.params.next) {
            // The contact was just linked to its conversation: show its WhatsApp button.
            await record.load();
        }
    },
});

patch(phoneField, {
    extractProps({ options }) {
        const props = super.extractProps(...arguments);
        // Quick-create forms that switch the SMS button off do not get a WhatsApp button either.
        props.enableWhatsapp = options.enable_whatsapp ?? options.enable_sms;
        return props;
    },
});
