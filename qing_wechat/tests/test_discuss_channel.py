from importlib import util

from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open
from odoo.tools.image import image_process
from odoo.tools.misc import file_path

from .common import create_account

LOGO = 'qing_wechat/static/description/images/wechat-logo.png'
MIGRATION = 'qing_wechat/migrations/20.0.1.1.1/post-migrate.py'


@tagged('post_install', '-at_install')
class TestWeChatChatAvatar(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.account = create_account(cls.env)
        cls.follower = cls.env['qing.wechat.follower'].create({
            'account_id': cls.account.id, 'openid': 'avatar-openid', 'subscribed': True,
        })
        with file_open(LOGO, 'rb') as icon_file:
            cls.expected = image_process(icon_file.read(), size=(128, 128))

    def test_new_chat_shows_the_wechat_mark(self):
        channel = self.follower._ensure_discuss_channel()
        self.assertEqual(bytes(channel.image_128), self.expected)

    def test_upgrade_gives_existing_chats_the_wechat_mark(self):
        channel = self.follower._ensure_discuss_channel()
        channel.image_128 = False
        other = self.env['discuss.channel'].create({'name': 'Unrelated group', 'channel_type': 'group'})
        spec = util.spec_from_file_location('qing_wechat_avatar_migration', file_path(MIGRATION))
        migration = util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        migration.migrate(self.env.cr, '20.0.1.1.0')
        self.env.invalidate_all()
        self.assertEqual(bytes(channel.image_128), self.expected)
        self.assertFalse(other.image_128)
