"""Учётные записи, видимость по ролям, исправление и отмена записей."""
import json

from passport.service import access, auth, batches, config, core, events, queries, records, review, users
from tests.test_service import Base, service_book

PASSWORD = 'correct-horse-7'


class AuthTest(Base):
    def setUp(self):
        super().setUp()
        users.create(self.con, self.boss, {'login': 'ivanov', 'full_name': 'Иванов И.', 'role': 'operator',
                                           'groups': ['Раздой'], 'password': PASSWORD})
        self.uid = self.value("SELECT id FROM app_user WHERE login = 'ivanov'")

    def test_password_is_hashed_and_never_returned(self):
        stored = self.value('SELECT password_hash FROM app_user WHERE id = ?', self.uid)
        self.assertTrue(stored.startswith('scrypt$'))
        self.assertNotIn(PASSWORD, stored)
        for payload in (users.listing(self.con, self.boss), users.activity(self.con, self.boss),
                        queries.audit(self.con, self.boss)):
            dumped = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn(stored, dumped)
            self.assertNotIn('password_hash', dumped)
            self.assertNotIn(PASSWORD, dumped)

    def test_login_logout(self):
        token, user = auth.login(self.con, 'Ivanov', PASSWORD)
        self.assertEqual((user.role, user.groups, user.full_name), ('operator', ('Раздой',), 'Иванов И.'))
        self.assertNotEqual(self.value('SELECT token_hash FROM session'), token)
        self.assertEqual(auth.authenticate(self.con, token).id, self.uid)
        auth.logout(self.con, token)
        with self.assertRaises(core.Unauthorized):
            auth.authenticate(self.con, token)

    def test_wrong_credentials_and_lock(self):
        for name in ('ivanov', 'nobody', 'zoo', 'import'):  # у zoo и import нет пароля
            with self.assertRaises(core.Unauthorized):
                auth.login(self.con, name, 'wrong-password')
        for _ in range(4):
            with self.assertRaises(core.Unauthorized):
                auth.login(self.con, 'ivanov', 'wrong-password')
        with self.assertRaises(auth.TooManyAttempts):
            auth.login(self.con, 'ivanov', PASSWORD)
        users.update(self.con, self.boss, self.uid, {'password': 'new-password-9', 'reason': 'сброс'})
        auth.login(self.con, 'ivanov', 'new-password-9')

    def test_expired_and_idle_sessions(self):
        for column, value in (('expires_at', '2000-01-01 00:00:00'), ('last_seen', '2000-01-01 00:00:00')):
            token, _ = auth.login(self.con, 'ivanov', PASSWORD)
            self.con.execute(f'UPDATE session SET {column} = ?', (value,))
            with self.assertRaises(core.Unauthorized):
                auth.authenticate(self.con, token)

    def test_disabling_and_role_change_end_sessions(self):
        for change in ({'is_active': False}, {'is_active': True}, {'role': 'vet'}):
            if change == {'is_active': True}:
                users.update(self.con, self.boss, self.uid, {**change, 'reason': 'r'})
                continue
            token, _ = auth.login(self.con, 'ivanov', PASSWORD)
            users.update(self.con, self.boss, self.uid, {**change, 'reason': 'r'})
            with self.assertRaises(core.Unauthorized):
                auth.authenticate(self.con, token)

    def test_user_management_is_for_manager(self):
        for user in (self.zoo, self.vet, self.oper):
            with self.assertRaises(core.Forbidden):
                users.listing(self.con, user)
            with self.assertRaises(core.Forbidden):
                users.update(self.con, user, self.uid, {'role': 'manager', 'reason': 'r'})
        with self.assertRaises(core.Invalid):
            users.update(self.con, self.boss, self.boss.id, {'is_active': False, 'reason': 'r'})
        with self.assertRaises(core.Invalid):
            users.create(self.con, self.boss, {'login': 'weak', 'full_name': 'X', 'role': 'vet', 'password': '123'})

    def test_demo_accounts_work_only_in_demo_mode(self):
        auth.seed_demo(self.con)
        account = auth.demo_accounts()[0]
        with self.assertRaises(core.Unauthorized):
            auth.login(self.con, account['login'], account['password'], demo=False)
        token, _ = auth.login(self.con, account['login'], account['password'], demo=True)
        with self.assertRaises(core.Unauthorized):
            auth.authenticate(self.con, token, demo=False)


class VisibilityTest(Base):
    def setUp(self):
        super().setUp()
        self.calf = self.value("SELECT id FROM animal WHERE inj = 'KZT100000003'")  # выбыл, не на участке
        self.young = self.value("SELECT id FROM animal WHERE inj = 'KZT100000002'")

    def test_operator_sees_only_own_zone(self):
        self.assertEqual([a['animal_id'] for a in queries.search(self.con, self.oper)['items']], [self.cow])
        self.assertEqual(queries.dashboard(self.con, self.oper)['herd'], 1)
        for call in (lambda: queries.passport(self.con, self.oper, self.young),
                     lambda: queries.history(self.con, self.oper, self.young),
                     lambda: events.add_event(self.con, self.oper, self.young, 'movement',
                                              {'date': '2024-07-01', 'to_group': 'Раздой'})):
            with self.assertRaises(core.Forbidden):
                call()

    def test_own_record_keeps_animal_visible_but_only_own_records(self):
        events.add_event(self.con, self.oper, self.cow, 'milk_test', {'date': '2023-07-01', 'milk_kg': 20})
        events.add_event(self.con, self.zoo, self.cow, 'movement', {'date': '2023-08-01', 'to_group': 'Дойное 1'})
        card = queries.passport(self.con, self.oper, self.cow)
        self.assertFalse(card['in_zone'])
        self.assertEqual([m['test_date'] for lac in card['lactations'] for m in lac['milk']], ['2023-07-01'])
        self.assertEqual((card['movements'], card['calvings'], card['timeline']), ([], [], []))
        self.assertEqual({i['login'] for i in queries.history(self.con, self.oper, self.cow)['items']}, {'oper'})

    def test_sections_by_role(self):
        card = lambda user: queries.passport(self.con, user, self.cow)
        zoo, vet, oper, boss = (card(u) for u in (self.zoo, self.vet, self.oper, self.boss))
        self.assertEqual((zoo['health'], zoo['procedures'], oper['health'], oper['disposal']), ([], [], [], []))
        self.assertEqual((vet['inseminations'], vet['lactations'], vet['offspring']), ([], [], []))
        self.assertTrue(vet['health'] and vet['procedures'] and boss['health'] and boss['inseminations'])
        self.assertTrue(zoo['inseminations'] and zoo['lactations'] and oper['lactations'])
        self.assertIsNone(vet['animal']['completeness'])
        self.assertNotIn('Болезнь', {e['event'] for e in zoo['timeline']})
        leukosis = next(i for i in zoo['issues'] if i['rule'] == 'VT-01')
        self.assertNotIn('Лейкоз', leukosis['message'])
        self.assertFalse({i['rule'] for i in zoo['issues']} - access.rules(self.zoo))
        for user, entity in ((self.zoo, 'health_case'), (self.vet, 'milk_test')):
            self.assertNotIn(entity, {i['entity'] for i in
                                      queries.history(self.con, user, self.cow, include_import=True)['items']})
            self.assertNotIn(entity, {i['entity'] for i in queries.audit(self.con, user, channel='import')['items']})

    def test_vet_details_do_not_leak_to_other_roles(self):
        for user in (self.zoo, self.oper):
            dumped = json.dumps([queries.dashboard(self.con, user), queries.passport(self.con, user, self.cow),
                                 queries.search(self.con, user)], ensure_ascii=False)
            for secret in ('Лейкоз', 'Мастит', 'Мастиет'):
                self.assertNotIn(secret, dumped, (user.role, secret))
        self.assertNotIn('Лейкоз', json.dumps(review.issues(self.con, self.zoo, rule='VT-01'), ensure_ascii=False))
        self.assertEqual(review.quarantine(self.con, self.zoo)['total'], 0)  # строка ветжурнала
        self.assertEqual(review.quarantine(self.con, self.boss)['total'], 1)

    def test_closed_sections(self):
        calls = {
            'quarantine': lambda u: review.quarantine(self.con, u),
            'cards': lambda u: review.duplicates(self.con, u),
            'issues': lambda u: review.issues(self.con, u),
            'imports': lambda u: batches.listing(self.con, u),
            'errors': lambda u: batches.errors(self.con, u, 1),
            'settings': lambda u: config.listing(self.con, u),
        }
        for name, call in calls.items():
            with self.assertRaises(core.Forbidden, msg=name):
                call(self.oper)
        for name in ('cards', 'imports', 'errors'):
            with self.assertRaises(core.Forbidden, msg=name):
                calls[name](self.vet)
        with self.assertRaises(core.Forbidden):
            review.quarantine(self.con, self.vet, sheet='Перемещения')
        with self.assertRaises(core.Forbidden):
            queries.search(self.con, self.zoo, rule='VT-02')
        with self.assertRaises(core.Forbidden):
            queries.search(self.con, self.vet, completeness='Полный')
        with self.assertRaises(core.Forbidden):
            review.issues(self.con, self.vet, rule='MV-01')


class RecordTest(Base):
    def add(self, user, kind, **data):
        events.add_event(self.con, user, self.cow, kind, data)

    def last(self, table):
        return self.value(f'SELECT max(id) FROM {table}')

    def edit(self, user, kind, rid, **data):
        return records.edit(self.con, user, kind, rid, {'reason': 'ошибка ввода', **data})

    def cancel(self, user, kind, rid):
        return records.cancel(self.con, user, kind, rid, {'reason': 'внесено по ошибке'})

    def test_edit_is_saved_with_old_and_new_values(self):
        self.add(self.oper, 'milk_test', date='2023-07-01', milk_kg=20)
        rid = self.last('milk_test')
        self.edit(self.oper, 'milk_test', rid, milk_kg=24.5)
        self.assertEqual(self.value('SELECT milk_kg FROM milk_test WHERE id = ?', rid), 24.5)
        entry = queries.history(self.con, self.zoo, self.cow)['items'][0]
        self.assertEqual((entry['user_id'], entry['user_name'], entry['role'], entry['action'], entry['reason']),
                         (self.oper.id, 'oper', 'operator', 'update', 'ошибка ввода'))
        self.assertIn({'field': 'milk_kg', 'old': 20.0, 'new': 24.5}, entry['changes'])

    def test_reason_required_and_stale_version_rejected(self):
        self.add(self.oper, 'milk_test', date='2023-07-01', milk_kg=20)
        rid = self.last('milk_test')
        with self.assertRaises(core.Invalid):
            records.edit(self.con, self.oper, 'milk_test', rid, {'milk_kg': 21})
        with self.assertRaises(core.Invalid):
            records.cancel(self.con, self.oper, 'milk_test', rid, {'reason': ' '})
        version = records.get(self.con, self.oper, 'milk_test', rid)['version']
        self.edit(self.zoo, 'milk_test', rid, milk_kg=22, version=version)
        with self.assertRaises(core.Blocked):
            self.edit(self.oper, 'milk_test', rid, milk_kg=23, version=version)

    def test_bad_input_is_rejected(self):
        self.add(self.oper, 'milk_test', date='2023-07-01', milk_kg=20)
        rid = self.last('milk_test')
        for data in ({'milk_kg': 500}, {'milk_kg': [1]}, {'date': "2023-07-01'; DROP TABLE animal;--"},
                     {'date': '2999-01-01'}, {'fat_pct': {'a': 1}}, {}):
            with self.assertRaises(core.Invalid, msg=data):
                self.edit(self.oper, 'milk_test', rid, **data)
        for data in ({'bull_id': [1], 'date': '2023-07-01'}, {'bull_id': 10 ** 30, 'date': '2023-07-01'}):
            with self.assertRaises(core.Invalid, msg=data):
                self.add(self.zoo, 'insemination', **data)
        self.assertEqual(self.value('SELECT count(*) FROM animal'), 3)

    def test_operator_only_own_and_fresh(self):
        imported = self.value('SELECT min(id) FROM milk_test')
        for action in (lambda: self.edit(self.oper, 'milk_test', imported, milk_kg=1),
                       lambda: self.cancel(self.oper, 'milk_test', imported),
                       lambda: self.edit(self.vet, 'milk_test', imported, milk_kg=1)):
            with self.assertRaises(core.Forbidden):
                action()
        self.add(self.oper, 'milk_test', date='2023-07-01', milk_kg=20)
        rid = self.last('milk_test')
        config.change(self.con, self.zoo, 'operator_edit_hours', {'value': 0, 'reason': 'проверка'})
        with self.assertRaises(core.Forbidden):
            self.edit(self.oper, 'milk_test', rid, milk_kg=21)
        self.edit(self.zoo, 'milk_test', rid, milk_kg=21)

    def test_cancel_keeps_audit_and_allows_reentry(self):
        self.add(self.oper, 'milk_test', date='2023-07-01', milk_kg=20)
        rid = self.last('milk_test')
        self.cancel(self.oper, 'milk_test', rid)
        self.assertIsNone(self.con.execute('SELECT 1 FROM milk_test WHERE id = ?', (rid,)).fetchone())
        entry = queries.history(self.con, self.zoo, self.cow)['items'][0]
        self.assertEqual((entry['action'], entry['user_name'], entry['reason']), ('cancel', 'oper', 'внесено по ошибке'))
        self.assertIn({'field': 'milk_kg', 'old': 20.0, 'new': None}, entry['changes'])
        snapshot = json.loads(self.value('SELECT snapshot FROM reversal'))
        self.assertEqual(snapshot[0]['row']['milk_kg'], 20.0)
        self.add(self.oper, 'milk_test', date='2023-07-01', milk_kg=25)

    def test_cancelled_import_record_does_not_return(self):
        rid = self.value("SELECT id FROM milk_test WHERE test_date = '2023-04-10'")
        self.cancel(self.zoo, 'milk_test', rid)
        report = self.load(service_book())
        self.assertEqual(report['sheets']['Контрольные дойки']['conflict'], 1)
        self.assertEqual(self.value("SELECT count(*) FROM milk_test WHERE test_date = '2023-04-10'"), 0)

    def test_cancelled_quarantine_link_does_not_return(self):
        item = review.quarantine(self.con, self.vet)['items'][0]
        review.decide_quarantine(self.con, self.vet, item['row_id'],
                                 {'action': 'link', 'animal_id': self.cow, 'comment': 'по бирке'})
        self.cancel(self.vet, 'health', self.last('treatment'))
        self.load(service_book())
        self.assertEqual(self.value('SELECT count(*) FROM treatment'), 1)

    def test_corrected_import_key_is_not_duplicated(self):
        rid = self.value("SELECT id FROM milk_test WHERE test_date = '2023-04-10'")
        self.edit(self.zoo, 'milk_test', rid, date='2023-04-11')
        self.load(service_book())
        self.assertEqual(self.value('SELECT count(*) FROM milk_test'), 2)

    def test_reused_id_after_cancel_is_not_treated_as_edited(self):
        self.add(self.zoo, 'milk_test', date='2023-07-01', milk_kg=20)
        rid = self.last('milk_test')
        self.cancel(self.zoo, 'milk_test', rid)
        data = service_book()
        data['Контрольные дойки'].append((9, {**data['Контрольные дойки'][0][1], 'Test date': '2023-08-10'}))
        self.load(data)
        self.assertEqual(self.last('milk_test'), rid)
        data['Контрольные дойки'][-1][1]['Milk (kg)'] = 30
        self.assertEqual(self.load(data)['sheets']['Контрольные дойки']['updated'], 1)

    def test_cancel_calving_removes_new_calf_card(self):
        self.add(self.oper, 'calving', date='2024-03-01', ease='лёгкий', calves=[{'sex': 'F', 'inv': '77'}])
        rid = self.last('calving')
        calf = self.value("SELECT animal_id FROM animal_identifier WHERE value = '77'")
        events.add_event(self.con, self.zoo, calf, 'movement', {'date': '2024-03-02', 'to_group': 'Профилакторий'})
        with self.assertRaises(core.Blocked):
            self.cancel(self.oper, 'calving', rid)
        self.assertEqual(self.value('SELECT count(*) FROM calving_calf'), 3)
        self.cancel(self.zoo, 'movement', self.last('movement'))
        self.cancel(self.oper, 'calving', rid)
        self.assertEqual((self.value('SELECT count(*) FROM calving'), self.value('SELECT count(*) FROM animal')), (1, 3))

    def test_cancel_disposal_reopens_numbers(self):
        self.add(self.zoo, 'disposal', date='2023-07-10', type='гибель', reason='x', act_no='9/23')
        self.cancel(self.boss, 'disposal', self.last('disposal'))
        self.assertEqual(self.value('SELECT count(*) FROM animal_identifier WHERE animal_id = ? AND valid_to IS NOT NULL',
                                    self.cow), 0)
        self.assertEqual(self.value('SELECT status FROM v_passport WHERE animal_id = ?', self.cow), 'в стаде')

    def test_vet_records_and_hold_date(self):
        rid = self.last('treatment')
        with self.assertRaises(core.Forbidden):
            self.edit(self.zoo, 'health', rid, course_days=5)
        self.edit(self.vet, 'health', rid, course_days=5)
        self.assertEqual(self.value('SELECT milk_hold_until FROM treatment WHERE id = ?', rid), '2023-06-11')
        self.assertEqual(self.value('SELECT raw_text FROM health_case'), 'Мастит (з/л четв.)')
        self.cancel(self.vet, 'health', rid)
        self.assertEqual(self.value('SELECT count(*) FROM health_case'), 0)
        self.assertEqual(self.load(service_book())['sheets']['Ветжурнал']['conflict'], 1)

    def test_reversal_log_is_immutable_and_blocks_rollback(self):
        self.cancel(self.zoo, 'movement', self.value('SELECT max(id) FROM movement'))
        with self.assertRaises(Exception):
            self.con.execute('DELETE FROM reversal')
        with self.assertRaises(core.Blocked):
            batches.rollback(self.con, self.zoo, 1, {'dry_run': True})
