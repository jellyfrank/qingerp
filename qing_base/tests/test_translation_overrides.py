from unittest.mock import patch

from odoo.tests import TransactionCase, tagged
from odoo.tools.misc import file_path
from odoo.tools.translate import PoFileReader

from odoo.addons.qing_base.models import ir_module_module


@tagged('post_install', '-at_install')
class TestTranslationOverrides(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env['res.lang']._activate_lang('zh_CN')
        cls.Module = cls.env['ir.module.module']

    def test_shipped_corrections_parse_and_name_their_records(self):
        with open(file_path('qing_base/i18n_overrides/zh_CN.po'), 'rb') as fileobj:
            rows = list(PoFileReader(fileobj))
        self.assertTrue(rows)
        for row in rows:
            self.assertIn(row['type'], ('model', 'model_terms'))
            self.assertTrue(row['value'], row['src'])
            self.assertNotEqual(row['module'], 'qing_base', 'corrections target other apps')

    def test_corrections_overwrite_native_terms_and_skip_missing_records(self):
        menu = self.env.ref('base.menu_management')
        menu.with_context(lang='zh_CN').name = '应用'
        with patch.object(ir_module_module, 'QING_TRANSLATION_OVERRIDES',
                          'qing_base/tests/i18n_overrides/%s.po'):
            self.Module._qing_apply_translation_overrides(['en_US', 'zh_CN'])
        self.env.invalidate_all()
        self.assertEqual(menu.with_context(lang='zh_CN').name, '应用（测试更正）')
        self.assertEqual(menu.with_context(lang='en_US').name, 'Apps')

    def test_every_terms_load_reapplies_the_corrections(self):
        with patch.object(type(self.Module), '_qing_apply_translation_overrides') as apply:
            self.Module._load_module_terms(['qing_base'], ['zh_CN'])
        apply.assert_called_once_with(['zh_CN'])

    def test_sale_payment_count_and_payment_menus_get_their_own_words(self):
        view = self.env.ref('sale.view_order_form', raise_if_not_found=False)
        if not view:
            self.skipTest('Sales is not installed')
        self.Module._qing_apply_translation_overrides(['zh_CN'])
        self.env.invalidate_all()
        self.assertIn('string="付款"', view.with_context(lang='zh_CN').arch_db)
        menu = self.env.ref('sale.payment_provider_menu')
        self.assertEqual(menu.with_context(lang='zh_CN').name, '支付提供商')

    def test_unit_of_measure_label_is_corrected_where_installed(self):
        field = self.env.ref('sale.field_sale_order_line__product_uom_id', raise_if_not_found=False)
        if not field:
            self.skipTest('Sales is not installed')
        self.Module._qing_apply_translation_overrides(['zh_CN'])
        self.env.invalidate_all()
        self.assertEqual(field.with_context(lang='zh_CN').field_description, '单位')
        self.assertEqual(field.with_context(lang='en_US').field_description, 'Unit')
