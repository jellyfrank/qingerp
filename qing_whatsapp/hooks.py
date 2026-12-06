from odoo.addons.qing_base.hooks import prepare_view_visibility, restore_view_visibility


def pre_init_hook(env):
    prepare_view_visibility(env.cr)


def post_init_hook(env):
    restore_view_visibility(env.cr)
