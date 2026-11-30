"""HTTP: настоящий сервер на свободном порту. Пропускается, если нет fastapi/uvicorn."""
import http.cookiejar
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import uvicorn

    from passport.api import create_app
except ImportError:  # веб-часть необязательна для ядра
    uvicorn = None

from passport import importer
from passport.service import auth
from scripts.make_demo_file import write_xlsx
from tests.test_passport import COW
from tests.test_service import service_book


def as_sheets(data):
    return {name: [importer.SHEETS[name]] + [[row[c] for c in importer.SHEETS[name]] for _, row in data.get(name, [])]
            for name in importer.SHEETS}


@unittest.skipIf(uvicorn is None, 'не установлены fastapi и uvicorn')
class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        path = Path(cls.folder.name) / 'api.db'
        app = create_app(path, demo=True)
        config = uvicorn.Config(app, host='127.0.0.1', port=0, log_level='critical')
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()
        deadline = time.time() + 20
        while not cls.server.started:
            if time.time() > deadline:
                raise RuntimeError('сервер не запустился')
            time.sleep(0.05)
        port = cls.server.servers[0].sockets[0].getsockname()[1]
        cls.base = f'http://127.0.0.1:{port}'
        cls.book = Path(cls.folder.name) / 'book.xlsx'
        write_xlsx(cls.book, as_sheets(service_book()))

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(20)
        cls.folder.cleanup()

    def client(self):
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

        def call(path, method='GET', body=None, raw=None, headers=None, marker=True):
            data = raw if raw is not None else None if body is None else json.dumps(body).encode()
            request = urllib.request.Request(self.base + path, method=method, data=data)
            if marker:
                request.add_header('X-Requested-With', 'passport')
            request.add_header('Content-Type', 'application/octet-stream' if raw is not None else 'application/json')
            for k, v in (headers or {}).items():
                request.add_header(k, v)
            try:
                with opener.open(request, timeout=60) as response:
                    content, status, info = response.read(), response.status, response.headers
            except urllib.error.HTTPError as e:
                content, status, info = e.read(), e.code, e.headers
            call.headers = info
            return status, json.loads(content) if 'json' in info.get('content-type', '') else content
        call.jar = jar
        return call

    def signed_in(self, login):
        account = next(a for a in auth.demo_accounts() if a['login'] == login)
        call = self.client()
        status, me = call('/api/auth/login', 'POST', {'login': login, 'password': account['password']})
        self.assertEqual((status, me['login']), (200, login))
        return call

    def test_1_every_route_requires_session(self):
        guest = self.client()
        for path in ('/api/auth/me', '/api/refs', '/api/dashboard', '/api/animals', '/api/animals/1',
                     '/api/animals/1/history', '/api/records/milk_test/1', '/api/quarantine', '/api/issues',
                     '/api/duplicates', '/api/audit', '/api/imports', '/api/imports/1/errors.csv', '/api/settings',
                     '/api/users', '/api/activity', '/api/analytics', '/api/analytics/initiative',
                     '/api/analytics/herd/report', '/api/analytics/economy/export.csv', '/api/fast/config',
                     '/api/fast/search?q=1', '/api/fast/animals/1', '/api/fast/entries', '/api/animals/1/documents',
                     '/api/documents/1', '/api/scan?code=1', '/api/tasks',
                     '/api/group/options', '/api/group/animals', '/api/group/entries'):
            self.assertEqual(guest(path)[0], 401, path)
        for method, path in (('PATCH', '/api/animals/1'), ('POST', '/api/animals/1/events/milk_test'),
                             ('PATCH', '/api/records/milk_test/1'), ('POST', '/api/records/milk_test/1/cancel'),
                             ('POST', '/api/quarantine/1/decision'), ('POST', '/api/issues/1/decision'),
                             ('POST', '/api/duplicates/1/decision'), ('POST', '/api/imports'),
                             ('POST', '/api/imports/1/rollback'), ('PUT', '/api/settings/milk_max_kg'),
                             ('POST', '/api/users'), ('PATCH', '/api/users/1'), ('POST', '/api/auth/password'),
                             ('POST', '/api/auth/logout'), ('POST', '/api/fast/entries'), ('POST', '/api/animals/1/documents'),
                             ('POST', '/api/group/procedures'), ('POST', '/api/group/entries/1/cancel'),
                             ('POST', '/api/fast/voice')):
            self.assertEqual(guest(path, method, {})[0], 401, path)
        self.assertEqual(guest('/api/auth/me', headers={'X-User': 'boss'})[0], 401)  # прежний вход отключён
        self.assertEqual(guest('/api/auth/me', headers={'Host': 'evil.example'})[0], 400)
        for path in ('/docs', '/openapi.json'):
            self.assertEqual(guest(path)[0], 404, path)
        for path in ('/', '/app.js', '/style.css', '/scan.js', '/vendor/jsQR.js', '/today.js', '/group.js', '/voice.js', '/manifest.webmanifest', '/icon.svg',
                     '/assets/cow.png', '/assets/cloud.png'):
            self.assertEqual(guest(path)[0], 200, path)

    def test_2_login_cookie_and_logout(self):
        call = self.client()
        self.assertEqual(call('/api/auth/login', 'POST', {'login': 'zoo', 'password': 'nope-nope'})[0], 401)
        account = auth.demo_accounts()[0]
        credentials = {'login': account['login'], 'password': account['password']}
        self.assertEqual(call('/api/auth/login', 'POST', credentials, marker=False)[0], 403)
        status, me = call('/api/auth/login', 'POST', credentials)
        cookie = call.headers['set-cookie'].lower()
        self.assertIn('httponly', cookie)
        self.assertIn('samesite=strict', cookie)
        self.assertNotIn('token', json.dumps(me))
        self.assertNotIn('password', json.dumps(me))
        token = next(iter(call.jar)).value
        self.assertEqual(call('/api/auth/logout', 'POST', {})[0], 200)
        self.assertEqual(call('/api/auth/me')[0], 401)
        replay = self.client()
        self.assertEqual(replay('/api/auth/me', headers={'Cookie': f'passport_session={token}'})[0], 401)

    def test_3_scenario(self):
        content = self.book.read_bytes()
        zoo, vet, oper, boss = (self.signed_in(x) for x in ('zoo', 'vet', 'oper2', 'boss'))
        self.assertEqual(vet('/api/imports', 'POST', raw=content)[0], 403)
        self.assertEqual(zoo('/api/imports', 'POST', raw=b'not excel')[0], 422)
        status, preview = zoo('/api/imports?filename=book.xlsx', 'POST', raw=content)
        self.assertEqual((status, preview['committed']), (200, False))
        self.assertEqual(zoo('/api/dashboard')[1]['herd'], 0)
        self.assertEqual(zoo('/api/imports?filename=book.xlsx&commit=true', 'POST', raw=content)[0], 200)
        self.assertEqual(boss('/api/dashboard')[1]['herd'], 2)
        self.assertEqual(oper('/api/dashboard')[1]['herd'], 1)  # участок «Раздой»

        found = oper('/api/animals')[1]['items']
        cow = found[0]['animal_id']
        self.assertEqual(oper('/api/animals?q=' + urllib.parse.quote('зорька'))[1]['items'][0]['inj'], COW)
        other = [a for a in boss('/api/animals?status=herd')[1]['items'] if a['animal_id'] != cow][0]['animal_id']
        self.assertEqual(oper(f'/api/animals/{other}')[0], 403)

        scanned = lambda who, code, extra='': who('/api/scan?code=' + urllib.parse.quote(code, safe='') + extra)
        label = f'{self.base}/#/scan/INJ%3A{COW}'
        self.assertEqual(scanned(oper, label)[1]['matches'][0]['route'], f'#/animal/{cow}')
        self.assertEqual(scanned(vet, label, '&open=fast')[1]['matches'][0]['route'], f'#/fast/{cow}')
        self.assertEqual(scanned(boss, label, '&open=fast')[1]['matches'][0]['route'], f'#/animal/{cow}')
        self.assertEqual(scanned(oper, f'#/animal/{other}')[0], 403)
        self.assertEqual(scanned(boss, 'https://evil.example/')[0], 422)

        url = f'/api/animals/{cow}/events/milk_test'
        event = {'date': '2023-07-01', 'milk_kg': 21}
        self.assertEqual(vet(url, 'POST', event)[0], 403)
        self.assertEqual(boss(url, 'POST', event)[0], 403)
        self.assertEqual(oper(url, 'POST', event, marker=False)[0], 403)
        self.assertEqual(oper(url, 'POST', event)[0], 200)
        self.assertEqual(oper(url, 'POST', event)[0], 422)
        self.assertEqual(oper(url, 'POST', raw=b'{broken')[0], 422)

        card = oper(f'/api/animals/{cow}')[1]
        mine = next(m for lac in card['lactations'] for m in lac['milk'] if m['test_date'] == '2023-07-01')
        self.assertTrue(mine['can_edit'] and mine['author'] == 'Демо Оператор дойки')
        record = f"/api/records/milk_test/{mine['record_id']}"
        self.assertEqual(vet(record)[0], 403)
        self.assertEqual(oper(record, 'PATCH', {'milk_kg': 26, 'reason': 'опечатка'})[0], 200)
        self.assertEqual(oper(record)[1]['values']['milk_kg'], 26)
        entry = boss(f'/api/animals/{cow}/history')[1]['items'][0]
        self.assertEqual((entry['user_name'], entry['action']), ('Демо Оператор дойки', 'update'))
        self.assertEqual(oper(record + '/cancel', 'POST', {'reason': 'не та корова'})[0], 200)
        self.assertEqual(oper(record)[0], 404)

        for path in ('/api/quarantine', '/api/duplicates', '/api/imports', '/api/settings', '/api/users'):
            self.assertEqual(oper(path)[0], 403, path)
        for path in ('/api/users', '/api/activity', '/api/audit', '/api/imports', '/api/analytics',
                     '/api/analytics/economy'):
            status, payload = boss(path)
            self.assertEqual(status, 200, path)
            self.assertNotIn('password_hash', json.dumps(payload))
            self.assertNotIn('scrypt$', json.dumps(payload))
        self.assertEqual(zoo('/api/users')[0], 403)
        # пароль демо-руководителя общеизвестен: он не заводит и не меняет учётные записи
        self.assertTrue(boss('/api/users')[1]['readonly'])
        newcomer = {'login': 'intruder', 'full_name': 'Посторонний', 'role': 'manager', 'password': 'long-password-1'}
        self.assertEqual(boss('/api/users', 'POST', newcomer)[0], 403)
        first = boss('/api/users')[1]['items'][0]['id']
        self.assertEqual(boss(f'/api/users/{first}', 'PATCH', {'is_active': False, 'reason': 'проверка'})[0], 403)
        self.assertNotIn('intruder', json.dumps(boss('/api/users')[1]))
        self.assertEqual([t['id'] for t in vet('/api/analytics')[1]['tabs']], ['health'])
        self.assertEqual(vet('/api/analytics/economy')[0], 403)
        for suffix in ('/report', '/export.csv'):  # выгрузка проверяет права так же, как экран
            for who, tab in ((zoo, 'economy'), (zoo, 'health'), (vet, 'economy'), (oper, 'productivity'),
                             (oper, 'milking?group='), (boss, 'milking')):
                path = f'/api/analytics/{tab.split("?")[0]}{suffix}'
                if '?' in tab:
                    path += '?group=' + urllib.parse.quote('Сухостой')
                self.assertEqual(who(path)[0], 403, path)
            self.assertEqual(boss(f'/api/analytics/mastitis{suffix}')[0], 404)
            self.assertEqual(boss(f'/api/analytics/herd{suffix}?months=5')[0], 422)
        self.assertEqual(boss('/api/analytics/economy/report?price=100')[1]['parameters'][0][1], 100.0)
        self.assertEqual(boss('/api/analytics/mastitis')[0], 200)
        self.assertEqual(vet('/api/analytics/mastitis')[0], 403)
        vet_options = vet('/api/group/options')[1]
        herd_group = vet_options['groups'][0]['name']
        query = urllib.parse.urlencode({'group': herd_group, 'type': vet_options['procedures'][0]['name'],
                                        'date': vet_options['today']})
        status, listed = vet('/api/group/animals?' + query)
        self.assertEqual((status, listed['group']), (200, herd_group))
        self.assertEqual(vet('/api/group/entries')[0], 200)
        self.assertEqual(boss('/api/group/entries')[0], 200)
        for who in (zoo, oper):
            self.assertEqual(who('/api/group/entries')[0], 403)
        for who in (zoo, oper, boss):
            self.assertEqual(who('/api/group/options')[0], 403)
            self.assertEqual(who('/api/group/procedures', 'POST', {})[0], 403)
        self.assertEqual(vet('/api/group/procedures', 'POST', {}, marker=False)[0], 403)
        self.assertEqual(vet('/api/group/procedures', 'POST', {})[0], 422)
        phrase = {'text': 'корова 1 выздоровела'}
        status, parsed = vet('/api/fast/voice', 'POST', phrase)
        self.assertEqual((status, parsed['scenario']), (200, 'recovery'))
        status, parsed = zoo('/api/fast/voice', 'POST', phrase)
        self.assertEqual((status, parsed['scenario']), (200, None))
        self.assertEqual(boss('/api/fast/voice', 'POST', phrase)[0], 403)
        self.assertEqual(vet('/api/fast/voice', 'POST', phrase, marker=False)[0], 403)
        self.assertEqual(vet('/api/fast/voice', 'POST', {})[0], 422)
        for who in (zoo, vet, oper, boss):
            status, payload = who('/api/tasks')
            self.assertEqual(status, 200)
            self.assertTrue(payload['blocks'])
        self.assertEqual(boss('/api/imports/1/rollback', 'POST', {'dry_run': True})[0], 409)
        self.assertEqual(boss('/api/animals/999999999999999999999')[0], 404)


if __name__ == '__main__':
    unittest.main()
