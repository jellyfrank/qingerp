/** @odoo-module **/
import { menuIcons } from "./qing_menu_icons";

// Optional adapter for the QingERP online-service addons (qingerp_service_center
// and qingerp_fapiao_service, kept in their own repository). The app icon is
// registered with the other apps in qing_menu_icons.js. No business-addon import
// or dependency. Organizations reuse the company icon and access applications
// the SMS application icon, so the same idea keeps the same icon across apps.
const icons = {
    "qingerp_service_center.menu_service_installations": "installStats",
    "qingerp_service_center.menu_service_instances": "serverInstance",
    "qingerp_service_center.menu_service_organizations": "organization",
    "qingerp_service_center.menu_service_subscriptions": "subscription",
    "qingerp_service_center.menu_service_catalog": "serviceCatalog",
    "qingerp_service_center.menu_service_usage": "usageMeter",
    "qingerp_fapiao_service.menu_qingerp_fapiao_service_clients": "approval",
};
for (const [xmlid, icon] of Object.entries(icons)) {
    menuIcons.add(xmlid, icon);
}
