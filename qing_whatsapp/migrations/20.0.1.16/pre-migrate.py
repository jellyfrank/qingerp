from odoo.addons.qing_base.hooks import prepare_view_visibility


def migrate(cr, version):
    # This version adds a view on contacts. Where Website is installed, its required view column is
    # not known yet while this module loads, so the column takes its default for this upgrade.
    prepare_view_visibility(cr)
