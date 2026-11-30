"""Публичное размещение: вымышленные данные, вход под любой ролью, разрешённые имена сайта."""
import datetime as dt
import json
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
from passport.service import auth, batches, core, tasks
from scripts import hosted, synthetic_herd

ROOT = Path(__file__).resolve().parent.parent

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
        cls.con = db.open_db(cls.path)
        auth.seed_demo(cls.con)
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
        boss = self.user('boss')
        overview = dashboard.overview(self.con, boss)
        self.assertTrue(overview['alerts'])
        for tab in overview['tabs']:
            result = dashboard.tab(self.con, boss, tab['id'])
            self.assertTrue(any(s['value'] not in (0, None) for s in result['stats']), tab['id'])
        blocks = {b['key']: b['total'] for b in tasks.today(self.con, self.user('vet'))['blocks']}
        self.assertTrue(blocks['hold'] and blocks['positive'] and blocks['mastitis'], blocks)
        for login, tab in (('oper2', 'milking'), ('oper', 'maternity')):
            self.assertEqual(dashboard.overview(self.con, self.user(login))['tabs'][0]['id'], tab)

    def test_every_role_can_sign_in(self):
        accounts = auth.demo_accounts()
        self.assertEqual({a['role'] for a in accounts}, set(core.ROLES))
        for account in accounts:
            auth.login(self.con, account['login'], account['password'], demo=True)

    def test_initial_herd_cannot_be_rolled_back(self):
        first = self.con.execute('SELECT min(id) FROM import_batch').fetchone()[0]
        before = self.con.execute('SELECT count(*) FROM animal').fetchone()[0]
        for login in ('boss', 'zoo'):
            with self.assertRaises(core.Blocked):
                batches.rollback(self.con, self.user(login), first, {'dry_run': False, 'reason': 'проверка'})
        self.assertEqual(self.con.execute('SELECT count(*) FROM animal').fetchone()[0], before)

    def test_hosts(self):
        environment = {'RENDER_EXTERNAL_HOSTNAME': 'demo.onrender.com', 'PASSPORT_HOSTS': ' a.kz, ,b.kz'}
        self.assertEqual(hosted.allowed_hosts(environment), ['demo.onrender.com', 'a.kz', 'b.kz'])
        self.assertEqual(hosted.allowed_hosts({}), [])

    @unittest.skipIf(uvicorn is None, 'не установлены fastapi и uvicorn')
    def test_site_answers_only_to_its_names_and_sets_secure_cookie(self):
        app = create_app(self.path, demo=True, hosts=['demo.onrender.com'])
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
        offered = json.loads(call('/api/auth/demo', 'demo.onrender.com')[2])
        self.assertEqual(len(offered), 5)  # кнопки всех профилей на экране входа
        body = json.dumps({'login': offered[0]['login'], 'password': offered[0]['password']}).encode()
        status, headers, _ = call('/api/auth/login', 'demo.onrender.com', body)
        self.assertEqual(status, 200)
        self.assertIn('secure', headers['set-cookie'].lower())


class RenderFileTest(unittest.TestCase):
    def test_render_starts_the_synthetic_site(self):
        text = (ROOT / 'render.yaml').read_text(encoding='utf-8')
        self.assertIn('scripts/hosted.py build', text)
        self.assertIn('scripts/hosted.py serve', text)
        for private in ('.xlsx', 'demo.db', 'PASSWORD'):
            self.assertNotIn(private, text)


if __name__ == '__main__':
    unittest.main()
