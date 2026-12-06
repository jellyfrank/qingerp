"""Complete Qing catalog metadata after the full registry is available."""
from pathlib import Path

from odoo import api, models
from odoo.modules.module import get_module_path
from odoo.tools.translate import TranslationImporter

# Corrections of Odoo terms (not Qing Base's own terms), one po file per language.
QING_TRANSLATION_OVERRIDES = 'qing_base/i18n_overrides/%s.po'


class IrModuleModule(models.Model):
    _inherit = 'ir.module.module'

    def _register_hook(self):
        super()._register_hook()
        self._qing_complete_catalog_classification()

    @api.model
    def _load_module_terms(self, modules, langs, overwrite=False):
        super()._load_module_terms(modules, langs, overwrite=overwrite)
        self._qing_apply_translation_overrides(langs)

    @api.model
    def _qing_apply_translation_overrides(self, langs):
        """Re-apply QingERP's corrections of Odoo terms for ``langs``.

        Native po files load without overwriting, so a term that an app ships
        untranslated or with a misleading translation keeps it. Applying the
        corrections after every terms load also covers apps installed after
        Qing Base; entries for records that do not exist are skipped.
        """
        importer = TranslationImporter(self.env.cr, verbose=False)
        for lang in langs or ():
            if lang == 'en_US':
                continue
            # A base-language file first, then the specific one (zh, zh_CN).
            for code in dict.fromkeys((lang.split('_')[0], lang)):
                importer.load_file(QING_TRANSLATION_OVERRIDES % code, lang)
        importer.save(overwrite=True)

    @api.model
    def _qing_complete_catalog_classification(self):
        """Repair only empty classifications of Qing addons in this product bundle.

        CLI upgrades discover addons before base_import_module defines module_type.
        The full-registry hook runs after that optional field becomes available.
        """
        if 'module_type' not in self._fields or self.env.cr.readonly:
            return self.browse()
        bundle = Path(__file__).resolve().parents[2]
        domain = [('name', '=like', r'qing\_%'), ('module_type', '=', False)]
        candidates = self.search(domain)
        owned = self.browse()
        for module in candidates:
            addon_path = get_module_path(module.name, display_warning=False)
            if addon_path and Path(addon_path).resolve().parent == bundle:
                owned |= module
        if owned:
            owned.write({'module_type': 'official'})
        return owned
