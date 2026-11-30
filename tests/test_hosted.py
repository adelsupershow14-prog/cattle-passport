"""Публичное размещение: вымышленные данные, свои аккаунты, разрешённые имена сайта."""
import datetime as dt
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from passport import db
from passport.analytics import dashboard
from passport.service import auth, core, tasks
from scripts import hosted, synthetic_herd

ROOT = Path(__file__).resolve().parent.parent
PASSWORD = 'jury-password-for-tests'

try:
    import uvicorn
    from passport.api import create_app
except ImportError:  # веб-зависимости не установлены
    uvicorn = None


class SyntheticTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.folder, True)
        cls.path = cls.folder / 'hosted.db'
        cls.report = hosted.build(cls.path)
        hosted.accounts(cls.path, PASSWORD)
        cls.con = db.open_db(cls.path)
        cls.addClassCleanup(cls.con.close)

    def user(self, login):
        return core.get_user(self.con, login)

    def test_import_accepts_the_book_except_planned_rows(self):
        self.assertEqual(sorted(row[0] for row in self.report['quarantine']),
                         ['Ветжурнал', 'Ветжурнал', 'Контрольные дойки'], self.report['quarantine'][:10])

    def test_history_looks_real_and_has_some_gaps(self):
        states = dict(self.con.execute("""SELECT completeness, count(*) FROM v_passport
            WHERE status = 'в стаде' GROUP BY 1""").fetchall())
        self.assertGreater(states['Полный'], states.get('Неполный', 0))
        self.assertTrue(states.get('Неполный'), states)
        found = {row[0] for row in self.con.execute("SELECT DISTINCT rule FROM dq_issue WHERE status = 'open'")}
        self.assertTrue({'ML-03', 'VT-02', 'PD-02', 'VT-01', 'VT-03'} <= found, found)
        self.assertFalse(found & {'PD-03', 'CL-01', 'MV-01', 'MV-02', 'VT-04'}, found)  # ошибок генератора нет

    def test_deterministic_and_clearly_fictional(self):
        day = dt.date(2026, 11, 30)
        self.assertEqual(synthetic_herd.sheets(day), synthetic_herd.sheets(day))
        registry = synthetic_herd.sheets(day)['Реестр'][1:]
        self.assertTrue(all(row[1].startswith('KZT99') for row in registry))

    def test_every_screen_has_something_to_show(self):
        boss = self.user('jury-boss')
        overview = dashboard.overview(self.con, boss)
        self.assertTrue(overview['alerts'])
        for tab in overview['tabs']:
            result = dashboard.tab(self.con, boss, tab['id'])
            self.assertTrue(any(s['value'] not in (0, None) for s in result['stats']), tab['id'])
        blocks = {b['key']: b['total'] for b in tasks.today(self.con, self.user('jury-vet'))['blocks']}
        self.assertTrue(blocks['hold'] and blocks['positive'] and blocks['mastitis'], blocks)
        for login, tab in (('jury-milk', 'milking'), ('jury-maternity', 'maternity')):
            self.assertEqual(dashboard.overview(self.con, self.user(login))['tabs'][0]['id'], tab)

    def test_accounts_use_the_given_password_and_demo_ones_do_not_exist(self):
        for login, *_ in hosted.ACCOUNTS:
            auth.login(self.con, login, PASSWORD)
        for account in auth.demo_accounts():
            with self.assertRaises(core.Unauthorized):
                auth.login(self.con, account['login'], account['password'])
        hosted.accounts(self.path, PASSWORD + '-new')  # смена пароля после перезапуска
        auth.login(self.con, 'jury-boss', PASSWORD + '-new')
        hosted.accounts(self.path, PASSWORD)

    def test_weak_or_missing_password_stops_the_start(self):
        for value in (None, '', 'short'):
            with self.assertRaises(SystemExit):
                hosted.accounts(self.path, value)

    def test_hosts(self):
        environment = {'RENDER_EXTERNAL_HOSTNAME': 'demo.onrender.com', 'PASSPORT_HOSTS': ' a.kz, ,b.kz'}
        self.assertEqual(hosted.allowed_hosts(environment), ['demo.onrender.com', 'a.kz', 'b.kz'])
        self.assertEqual(hosted.allowed_hosts({}), [])

    @unittest.skipIf(uvicorn is None, 'не установлены fastapi и uvicorn')
    def test_site_answers_only_to_its_names_and_sets_secure_cookie(self):
        app = create_app(self.path, hosts=['demo.onrender.com'])
        server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=0, log_level='critical', proxy_headers=True,
                                               forwarded_allow_ips='*'))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (setattr(server, 'should_exit', True), thread.join(20)))
        deadline = time.time() + 20
        while not server.started:
            self.assertLess(time.time(), deadline, 'сервер не запустился')
            time.sleep(0.05)
        base = f'http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}'

        def call(path, host, data=None):
            request = urllib.request.Request(base + path, data=data, headers={
                'Host': host, 'X-Forwarded-Proto': 'https', 'X-Requested-With': 'passport'})
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    return response.status, response.headers, response.read()
            except urllib.error.HTTPError as error:
                return error.code, error.headers, error.read()

        self.assertEqual(call('/', 'demo.onrender.com')[0], 200)
        self.assertEqual(call('/', 'evil.example')[0], 400)
        self.assertEqual(call('/api/auth/demo', 'demo.onrender.com')[2], b'[]')
        body = f'{{"login": "jury-boss", "password": "{PASSWORD}"}}'.encode()
        status, headers, _ = call('/api/auth/login', 'demo.onrender.com', body)
        self.assertEqual(status, 200)
        self.assertIn('secure', headers['set-cookie'].lower())


class RenderFileTest(unittest.TestCase):
    def test_no_secret_in_repository(self):
        text = (ROOT / 'render.yaml').read_text(encoding='utf-8')
        self.assertIn('sync: false', text)
        self.assertIn('scripts/hosted.py serve', text)
        self.assertNotIn('--demo', text)


if __name__ == '__main__':
    unittest.main()
