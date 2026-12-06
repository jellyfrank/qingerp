from odoo import api, models


class ResGroups(models.Model):
    _inherit = 'res.groups'

    @api.model
    def _get_view_group_hierarchy(self):
        hierarchy = super()._get_view_group_hierarchy()
        category = self.env.ref(
            'qing_base.module_category_messaging_collaboration', raise_if_not_found=False,
        )
        if not category:
            return hierarchy

        # These optional Solutions modules retain their categories outside QingERP.
        privileges = hierarchy['privileges']
        moved_privileges = {}
        for xmlid in (
            'mommy_wework.privilege_wework',
            'mommy_dingtalk.privilege_dingtalk',
            'mommy_lark.privilege_mommy_lark',
        ):
            privilege = self.env.ref(xmlid, raise_if_not_found=False)
            if not privilege:
                continue
            definition = privileges.get(privilege.id)
            if definition and definition['group_ids'] and definition['category_id'] != category.id:
                moved_privileges[privilege.id] = {**definition, 'category_id': category.id}
        if not moved_privileges:
            return hierarchy

        # Copy the category entries because Odoo caches the parent hierarchy.
        categories = {
            item['id']: {
                **item,
                'privilege_ids': [
                    privilege_id for privilege_id in item['privilege_ids']
                    if privilege_id not in moved_privileges
                ],
            }
            for item in hierarchy['categories']
        }
        categories.setdefault(category.id, {
            'id': category.id, 'name': category.name, 'privilege_ids': [],
        })['privilege_ids'].extend(moved_privileges)
        ordered_categories = self.env['ir.module.category'].search([('id', 'in', list(categories))])
        return {
            **hierarchy,
            'privileges': {**privileges, **moved_privileges},
            'categories': [
                categories[item.id] for item in ordered_categories
                if categories[item.id]['privilege_ids']
            ],
        }
