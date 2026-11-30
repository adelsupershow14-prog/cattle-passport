"""Меню: объединённые разделы, «Ещё» и отсутствие повторов."""
import re
import unittest
from pathlib import Path

from passport import api
from passport.service import core

WEB = Path(__file__).resolve().parent.parent / 'passport' / 'web'
read = lambda name: (WEB / name).read_text(encoding='utf-8')


class MenuTest(unittest.TestCase):
    def setUp(self):
        self.page, self.app = read('index.html'), read('app.js')
        nav = self.page[self.page.index('<nav id="nav"'):self.page.index('</nav>')]
        self.main = re.findall(r'data-page="([a-z]+)"', nav[:nav.index('<details')])
        self.more = re.findall(r'data-page="([a-z]+)"', nav[nav.index('<details'):])

    def test_short_main_menu(self):
        self.assertEqual(self.main, ['today', 'fast', 'animals', 'analytics'])
        self.assertEqual(self.more, ['review', 'imports', 'journal', 'settings', 'users'])

    def test_every_page_of_every_role_is_reachable(self):
        merged = {'dashboard': "'Сводка', '#/'", 'group': "'Группа', '#/group'"}  # переключатели внутри разделов
        for role in core.ROLES:
            for page in api.pages(core.User(1, 'x', role)):
                if page in merged:
                    self.assertIn(merged[page], self.app, (role, page))
                else:
                    self.assertIn(page, self.main + self.more, (role, page))

    def test_manager_controls_entries_from_journal(self):
        for part in ("'Все изменения', '#/journal'", "'Быстрые записи', '#/fast'", "'Групповые операции', '#/group'",
                     "can('record.cancel_any')", "(page === 'fast' && !enters())"):
            self.assertIn(part, self.app)

    def test_account_menu(self):
        account = self.page[self.page.index('<details id="account"'):self.page.index('</header>')]
        for part in ('class="menu account" hidden', '<summary id="who">', 'id="password"', 'id="logout"'):
            self.assertIn(part, account)
        self.assertIn('setupMenus();', self.app)

    def test_no_duplicated_lists(self):
        self.assertNotIn("critical('VT-01'", self.app)  # списки критичных животных только на «Сегодня»
        self.assertIn("href: '#/today'", self.app)
        self.assertIn('blocks.map(taskBlock)', read('today.js'))
        self.assertIn("can('analytics.report') ? data.blocks.find", read('today.js'))


class OfflineMessageTest(unittest.TestCase):
    def test_lost_connection_is_explained_in_russian(self):
        app = read('app.js')
        self.assertIn("const NO_LINK = 'Нет связи с сервером.", app)
        self.assertIn('{ offline: true }', app)
        for script in ('app.js', 'fast.js', 'group.js', 'scan.js', 'today.js', 'document.js'):
            self.assertNotIn('Failed to fetch', read(script), script)
        for script in ('fast.js', 'group.js'):  # подсказка, что повторная отправка безопасна
            self.assertIn('e.offline', read(script), script)


if __name__ == '__main__':
    unittest.main()
