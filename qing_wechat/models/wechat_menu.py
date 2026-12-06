from urllib.parse import urlparse

from odoo import api, fields, models
from odoo.exceptions import ValidationError

MENU_TYPES = [
    ('submenu', 'Show submenus'),
    ('click', 'Send a keyword'),
    ('view', 'Open a web page'),
    ('miniprogram', 'Open a Mini Program'),
    ('scancode_push', 'Scan a QR code'),
    ('location_select', 'Send a location'),
]
KEY_TYPES = frozenset({'click', 'scancode_push', 'location_select'})
URL_TYPES = frozenset({'view', 'miniprogram'})
MAX_TOP_MENUS = 3
MAX_SUB_MENUS = 5
MAX_TOP_NAME_BYTES = 16
MAX_SUB_NAME_BYTES = 60
MAX_KEY_BYTES = 128
MAX_URL_BYTES = 1024


def _byte_length(value):
    return len((value or '').encode())


class WechatMenu(models.Model):
    _name = 'qing.wechat.menu'

    _description = 'WeChat Menu Item'

    _order = 'sequence, id'

    _parent_store = True

    _check_company_auto = True

    def _button(self):
        """WeChat payload of one menu item."""
        self.ensure_one()
        if self.menu_type == 'submenu':
            if not self.child_ids:
                raise ValidationError(self.env._('Menu "%s" shows submenus but has none.', self.name))
            return {'name': self.name, 'sub_button': [child._button() for child in self.child_ids]}
        button = {'type': self.menu_type, 'name': self.name}
        if self.menu_type in KEY_TYPES:
            button['key'] = self.key
        if self.menu_type in URL_TYPES:
            button['url'] = self.account_id._login_url(self.url) if self.login else self.url
        if self.menu_type == 'miniprogram':
            button.update(appid=self.mini_app_id, pagepath=self.mini_page_path)
        return button

    @api.constrains('parent_id', 'account_id', 'menu_type')
    def _check_structure(self):
        for menu in self:
            parent = menu.parent_id
            if parent and (parent.parent_id or parent.menu_type != 'submenu' or menu.menu_type == 'submenu'):
                raise ValidationError(self.env._('Only a top-level menu showing submenus can have submenus.'))
            if parent and parent.account_id != menu.account_id:
                raise ValidationError(self.env._('A submenu must belong to the same Official Account.'))
            siblings = self.search_count([('account_id', '=', menu.account_id.id), ('parent_id', '=', parent.id)])
            if not parent and siblings > MAX_TOP_MENUS:
                raise ValidationError(self.env._('WeChat allows 3 top-level menus at most.'))
            if parent and siblings > MAX_SUB_MENUS:
                raise ValidationError(self.env._('WeChat allows 5 submenus per menu at most.'))
            if menu.child_ids and menu.menu_type != 'submenu':
                raise ValidationError(self.env._('Menu "%s" has submenus, so its action must be "Show submenus".', menu.name))

    @api.constrains('name', 'parent_id', 'menu_type', 'key', 'url', 'mini_app_id', 'mini_page_path', 'login')
    def _check_values(self):
        for menu in self:
            if _byte_length(menu.name) > (MAX_SUB_NAME_BYTES if menu.parent_id else MAX_TOP_NAME_BYTES):
                raise ValidationError(self.env._(
                    'Menu name "%s" is too long: 5 Chinese characters for a top-level menu, 20 for a submenu.', menu.name))
            if menu.menu_type in KEY_TYPES and not (0 < _byte_length(menu.key) <= MAX_KEY_BYTES):
                raise ValidationError(self.env._('Menu "%s" needs a key of at most 128 bytes.', menu.name))
            if menu.menu_type in URL_TYPES:
                menu._check_url()
            if menu.menu_type == 'miniprogram' and not (menu.mini_app_id and menu.mini_page_path):
                raise ValidationError(self.env._('Menu "%s" needs the Mini Program AppID and page path.', menu.name))

    def _check_url(self):
        self.ensure_one()
        url = self.url or ''
        if self.login:
            # Signing in redirects within this database only.
            valid = url.startswith('/') and not url.startswith('//')
        else:
            valid = urlparse(url).scheme in ('http', 'https') and bool(urlparse(url).netloc)
        if not valid or _byte_length(url) > MAX_URL_BYTES:
            raise ValidationError(self.env._(
                'Menu "%s" needs a full http(s) address, or a path starting with "/" when it signs the user in.',
                self.name))

    @api.model
    def _payload(self, account):
        """Menu definition accepted by the ``menu/create`` endpoint."""
        top_menus = self.search([('account_id', '=', account.id), ('parent_id', '=', False)])
        return {'button': [menu._button() for menu in top_menus]}

    account_id = fields.Many2one('qing.wechat.account', required=True, ondelete='cascade', index=True,
                                 default=lambda self: self.env['qing.wechat.account'].search(
                                     [('company_id', '=', self.env.company.id)], limit=1))

    child_ids = fields.One2many('qing.wechat.menu', 'parent_id', string='Submenus')

    company_id = fields.Many2one(related='account_id.company_id', store=True, index=True)

    key = fields.Char(help='Sent to the account when tapped; use it as the keyword of a menu click reply.')

    login = fields.Boolean(string='Sign in first',
                           help='Sign bound users in before opening the page; the URL is then a path such as /my.')

    menu_type = fields.Selection(MENU_TYPES, string='Action', default='click', required=True)

    mini_app_id = fields.Char(string='Mini Program AppID')

    mini_page_path = fields.Char(string='Mini Program page')

    name = fields.Char(required=True)

    parent_id = fields.Many2one('qing.wechat.menu', string='Parent menu', ondelete='cascade', index=True,
                                domain="[('account_id', '=', account_id), ('parent_id', '=', False)]")

    parent_path = fields.Char(index=True)

    sequence = fields.Integer(default=10)

    url = fields.Char(string='URL')
