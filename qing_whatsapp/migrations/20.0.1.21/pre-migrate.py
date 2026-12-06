from odoo.addons.qing_base.hooks import prepare_view_visibility


def migrate(cr, version):
    # The conversation kanban and search views can load before Website defines its required view field.
    prepare_view_visibility(cr)
