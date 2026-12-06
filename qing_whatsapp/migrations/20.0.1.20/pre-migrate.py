from odoo.addons.qing_base.hooks import prepare_view_visibility


def migrate(cr, version):
    # The authorization dialog can load before Website defines its required view field.
    prepare_view_visibility(cr)
