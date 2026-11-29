"""Роли, журнал, разбор карантина, откат импорта, настройки и миграция."""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from passport import db, flags, importer, migrations
from passport.service import batches, config, core, events, queries, review
from tests.test_passport import COW, book, sheet

QUARANTINED = 'Зорька'


def service_book():
    """Книга из тестов ядра плюс участок для коровы, чтобы её видел оператор."""
    data = book()
    data['Перемещения'] += [(9, {**sheet('Перемещения', {'Дата': '11.03.2023', 'Инв. №': 1, 'Куда': 'Раздой'})[0][1]})]
    return data


class Base(unittest.TestCase):
    def setUp(self):
        self.con = db.connect(':memory:')
        core.ensure_demo_users(self.con)
        oper = self.con.execute("SELECT id FROM app_user WHERE login = 'oper'").fetchone()[0]
        self.con.execute("INSERT INTO user_group VALUES (?, 'Раздой')", (oper,))
        self.zoo, self.vet, self.oper, self.boss = (core.get_user(self.con, x) for x in ('zoo', 'vet', 'oper', 'boss'))
        self.load(service_book())
        self.cow = self.value('SELECT id FROM animal WHERE inj = ?', COW)

    def tearDown(self):
        self.con.close()

    def load(self, data):
        return importer.run_import(self.con, data, 'test.xlsx', str(len(str(data))), login='zoo', commit=True)

    def value(self, sql, *args):
        return self.con.execute(sql, args).fetchone()[0]

    def count(self, table):
        return self.value(f'SELECT count(*) FROM {table}')

    def delta(self, **sheets):
        """Книга только с новыми строками."""
        data = {name: [] for name in importer.SHEETS}
        for name, records in sheets.items():
            title = name.replace('_', ' ')
            data[title] = sheet(title, *records)
        return data

    def milk(self, date='2023-06-10', kg=25):
        return {'Animal ID': 1, 'Test date': date, 'Milk (kg)': kg, 'DIM': 90}


class RoleTest(Base):
    def event(self, user, kind, **data):
        return events.add_event(self.con, user, self.cow, kind, data)

    def test_matrix(self):
        health = dict(date='2023-07-01', diagnosis='Кетоз', drug='X', course_days=3, milk_hold_days=2)
        for user in (self.zoo, self.oper, self.boss):
            with self.assertRaises(core.Forbidden):
                self.event(user, 'health', **health)
        self.event(self.vet, 'health', **health)
        with self.assertRaises(core.Forbidden):
            self.event(self.vet, 'milk_test', date='2023-07-01', milk_kg=20)
        with self.assertRaises(core.Forbidden):
            self.event(self.boss, 'milk_test', date='2023-07-01', milk_kg=20)
        self.event(self.oper, 'milk_test', date='2023-07-01', milk_kg=20)

    def test_vet_moves_only_through_hospital(self):
        with self.assertRaises(core.Forbidden):
            self.event(self.vet, 'movement', date='2023-07-01', to_group='Сухостой')
        self.event(self.vet, 'movement', date='2023-07-01', to_group='Госпиталь')
        self.assertEqual(self.value('SELECT current_group FROM v_passport WHERE animal_id = ?', self.cow), 'Госпиталь')

    def test_other_actions(self):
        for user in (self.vet, self.oper):
            with self.assertRaises(core.Forbidden):
                batches.rollback(self.con, user, 1, {'dry_run': True})
        for user in (self.vet, self.oper, self.boss):
            with self.assertRaises(core.Forbidden):
                events.edit_animal(self.con, user, self.cow, {'name': 'X', 'reason': 'r'})
            with self.assertRaises(core.Forbidden):
                batches.upload(self.con, user, b'x', 'a.xlsx', False)
        with self.assertRaises(core.Forbidden):
            config.change(self.con, self.zoo, 'milk_hold_extra_days', {'value': 1, 'reason': 'r'})
        with self.assertRaises(core.Forbidden):
            config.change(self.con, self.vet, 'milk_max_kg', {'value': 70, 'reason': 'r'})
        with self.assertRaises(core.Forbidden):
            core.get_user(self.con, 'import')

    def test_validation_leaves_no_trace(self):
        audit = self.count('audit_log')
        for kind, data in (('milk_test', {'date': '2023-07-01', 'milk_kg': 99.9}),
                           ('milk_test', {'date': '2019-01-01', 'milk_kg': 20}),
                           ('milk_test', {'date': '2999-01-01', 'milk_kg': 20}),
                           ('disposal', {'date': '2023-03-01', 'type': 'гибель', 'reason': 'x', 'act_no': '9'}),
                           ('calving', {'date': '2024-03-01', 'ease': 'лёгкий', 'calves': [{'sex': 'F', 'inv': '1'}]})):
            with self.assertRaises(core.Invalid, msg=(kind, data)):
                self.event(self.zoo, kind, **data)
        self.assertEqual(self.count('audit_log'), audit)
        self.assertEqual(self.count('calving'), 1)

    def test_calving_creates_calf_card(self):
        self.event(self.oper, 'calving', date='2024-03-01', ease='лёгкий',
                   calves=[{'sex': 'F', 'inv': '77', 'weight_kg': 35}])
        calf = queries.search(self.con, self.zoo, q='77')['items'][0]
        self.assertEqual(calf['dam_id'], self.cow)
        self.assertEqual(self.value('SELECT lactation_no FROM calving ORDER BY date DESC LIMIT 1'), 2)


class JournalTest(Base):
    def test_who_when_role_and_what(self):
        events.edit_animal(self.con, self.zoo, self.cow, {'name': 'Милка', 'reason': 'сверка'})
        entry = queries.history(self.con, self.zoo, self.cow)['items'][0]
        self.assertEqual((entry['login'], entry['role'], entry['entity'], entry['action'], entry['reason']),
                         ('zoo', 'zootech', 'animal', 'update', 'сверка'))
        self.assertEqual(entry['changes'], [{'field': 'name', 'old': 'Зорька', 'new': 'Милка'}])
        self.assertTrue(entry['occurred_at'])

    def test_new_event_is_in_animal_history(self):
        events.add_event(self.con, self.oper, self.cow, 'milk_test', {'date': '2023-07-01', 'milk_kg': 20})
        items = queries.history(self.con, self.zoo, self.cow)['items']
        self.assertEqual([(i['login'], i['entity']) for i in items], [('oper', 'milk_test')])
        self.assertGreater(queries.history(self.con, self.zoo, self.cow, include_import=True)['total'], 5)

    def test_visibility(self):
        events.add_event(self.con, self.oper, self.cow, 'milk_test', {'date': '2023-07-01', 'milk_kg': 20})
        events.edit_animal(self.con, self.zoo, self.cow, {'name': 'Милка', 'reason': 'сверка'})
        self.assertEqual({i['login'] for i in queries.audit(self.con, self.oper)['items']}, {'oper'})
        self.assertEqual({i['login'] for i in queries.audit(self.con, self.boss)['items']}, {'oper', 'zoo'})

    def test_manual_value_survives_reimport(self):
        events.edit_animal(self.con, self.zoo, self.cow, {'name': 'Милка', 'reason': 'сверка'})
        report = self.load(service_book())
        self.assertEqual(report['sheets']['Реестр']['conflict'], 1)
        self.assertEqual(self.value('SELECT name FROM animal WHERE id = ?', self.cow), 'Милка')


class QuarantineTest(Base):
    def row(self):
        items = review.quarantine(self.con, self.vet)['items']
        self.assertEqual(len(items), 1)
        return items[0]

    def test_candidates_and_comment(self):
        item = self.row()
        self.assertEqual([c['animal_id'] for c in item['candidates']], [self.cow])
        with self.assertRaises(core.Invalid):
            review.decide_quarantine(self.con, self.vet, item['row_id'], {'action': 'defer', 'comment': ' '})
        with self.assertRaises(core.Forbidden):
            review.decide_quarantine(self.con, self.oper, item['row_id'], {'action': 'clarify', 'comment': 'x'})
        review.decide_quarantine(self.con, self.vet, item['row_id'], {'action': 'clarify', 'comment': 'какая корова?'})
        self.assertEqual(self.row()['state'], 'clarify')
        self.assertEqual(self.value("SELECT count(*) FROM audit_log WHERE entity = 'decision' AND channel = 'ui'"), 1)

    def test_link_creates_record_and_survives_reimport(self):
        item = self.row()
        data = {'action': 'link', 'animal_id': self.cow, 'comment': 'подтверждено по бирке'}
        for user in (self.zoo, self.oper, self.boss):
            with self.assertRaises(core.Forbidden):
                review.decide_quarantine(self.con, user, item['row_id'], data)
        self.assertEqual(self.count('decision'), 0)
        review.decide_quarantine(self.con, self.vet, item['row_id'], data)
        self.assertEqual(review.quarantine(self.con, self.vet)['total'], 0)
        self.assertEqual(self.count('health_case'), 2)
        self.assertEqual(self.value("SELECT count(*) FROM dq_issue WHERE rule = 'ID-05' AND status = 'open'"), 0)
        self.assertIn('health_case', {i['entity'] for i in queries.history(self.con, self.vet, self.cow)['items']})
        report = self.load(service_book())
        self.assertFalse(report['quarantine'])
        self.assertEqual(self.count('health_case'), 2)

    def test_failed_link_changes_nothing(self):
        item = self.row()
        calf = self.value("SELECT id FROM animal WHERE inj = 'KZT100000003'")  # выбыл до даты строки
        with self.assertRaises(core.Invalid):
            review.decide_quarantine(self.con, self.vet, item['row_id'],
                                     {'action': 'link', 'animal_id': calf, 'comment': 'x'})
        self.assertEqual((self.count('decision'), self.count('health_case')), (0, 1))

    def test_waive_flag(self):
        issue = self.value("SELECT id FROM dq_issue WHERE rule = 'VT-01'")
        with self.assertRaises(core.Forbidden):
            review.decide_issue(self.con, self.zoo, issue, {'action': 'waive', 'comment': 'x'})
        review.decide_issue(self.con, self.vet, issue, {'action': 'waive', 'comment': 'перепроверено'})
        flags.refresh(self.con)
        self.assertEqual(self.value('SELECT status FROM dq_issue WHERE id = ?', issue), 'waived')
        open_critical = [r[0] for r in self.con.execute(
            "SELECT rule FROM dq_issue WHERE animal_id = ? AND severity = 'critical' AND status = 'open'", (self.cow,))]
        self.assertEqual(open_critical, ['VT-03'])  # ожидание по молоку остаётся

    def test_merge_duplicate_card(self):
        data = service_book()
        first = dict(data['Реестр'][0][1])
        data['Реестр'].append((9, {**first, 'Инв. №': 2, 'Примечание': 'проверить'}))
        self.load(data)
        item = review.duplicates(self.con, self.zoo)['items'][0]
        dup, main = item['suspect']['animal_id'], item['originals'][0]['animal_id']
        body = {'action': 'merge', 'into_id': main, 'comment': 'копия'}
        with self.assertRaises(core.Forbidden):
            review.decide_card(self.con, self.vet, dup, body)
        review.decide_card(self.con, self.zoo, dup, body)
        self.assertEqual(self.value('SELECT record_state FROM animal WHERE id = ?', dup), 'merged')
        self.assertFalse(review.duplicates(self.con, self.zoo)['items'])


class CardFixTest(Base):
    def test_suspect_card_with_own_inj_becomes_active(self):
        data = service_book()
        data['Реестр'].append((9, {**data['Реестр'][0][1], 'Инв. №': 2, 'Примечание': 'проверить'}))
        self.load(data)
        dup = review.duplicates(self.con, self.zoo)['items'][0]['suspect']['animal_id']
        events.edit_animal(self.con, self.zoo, dup, {'inj': 'KZT100000009', 'breed': 'Помесь', 'reason': 'бирка'})
        self.assertEqual(self.value('SELECT record_state FROM animal WHERE id = ?', dup), 'active')
        self.assertFalse(review.duplicates(self.con, self.zoo)['items'])
        self.assertTrue(self.load(data)['quarantine'])  # файл расходится с ручной правкой — конфликт виден


class VetMovementTest(Base):
    def test_vet_cannot_fake_source_group(self):
        with self.assertRaises(core.Forbidden):
            events.add_event(self.con, self.vet, self.cow, 'movement',
                             {'date': '2023-07-01', 'from_group': 'Госпиталь', 'to_group': 'Сухостой'})


class RollbackTest(Base):
    def rollback(self, batch, dry_run=False):
        return batches.rollback(self.con, self.zoo, batch, {'dry_run': dry_run, 'reason': 'ошибочный файл'})

    def test_dry_run_changes_nothing(self):
        before = (self.count('animal'), self.count('audit_log'))
        result = self.rollback(1, dry_run=True)
        self.assertEqual(result['changes']['animal']['deleted'], 3)
        self.assertEqual((self.count('animal'), self.count('audit_log')), before)
        self.assertEqual(self.value('SELECT status FROM import_batch WHERE id = 1'), 'committed')

    def test_full_rollback_and_reload(self):
        self.rollback(1)
        for table in db.AUDITED:
            self.assertEqual(self.count(table), 0, table)
        self.assertEqual(review.quarantine(self.con, self.vet)['total'], 0)
        self.assertGreater(self.value("SELECT count(*) FROM audit_log WHERE action = 'rollback_delete'"), 0)
        self.assertEqual(self.load(service_book())['sheets']['Реестр']['inserted'], 2)
        with self.assertRaises(core.Blocked):
            self.rollback(1)

    def test_only_selected_batch_is_reverted(self):
        before = self.count('milk_test')
        batch = self.load(self.delta(Контрольные_дойки=[self.milk()]))['batch']
        self.rollback(batch)
        self.assertEqual((self.count('milk_test'), self.count('animal')), (before, 3))

    def test_restores_updated_values(self):
        data = service_book()
        data['Реестр'][0][1]['Кличка'] = 'Звёздочка'
        batch = self.load(data)['batch']
        self.rollback(batch)
        self.assertEqual(self.value('SELECT name FROM animal WHERE id = ?', self.cow), 'Зорька')

    def test_blocked_by_later_manual_work(self):
        events.edit_animal(self.con, self.zoo, self.cow, {'name': 'Милка', 'reason': 'сверка'})
        with self.assertRaises(core.Blocked) as caught:
            self.rollback(1)
        self.assertTrue(caught.exception.details)
        self.assertEqual(self.count('animal'), 3)

    def test_blocked_by_later_manual_event(self):
        events.add_event(self.con, self.oper, self.cow, 'milk_test', {'date': '2023-07-01', 'milk_kg': 20})
        with self.assertRaises(core.Blocked):
            self.rollback(1)
        self.assertEqual(self.count('animal'), 3)

    def test_blocked_by_later_batch_that_depends_on_it(self):
        self.load(self.delta(Контрольные_дойки=[self.milk()]))
        with self.assertRaises(core.Blocked):
            self.rollback(1)

    def test_blocked_by_quarantine_link(self):
        item = review.quarantine(self.con, self.vet)['items'][0]
        review.decide_quarantine(self.con, self.vet, item['row_id'],
                                 {'action': 'link', 'animal_id': self.cow, 'comment': 'x'})
        with self.assertRaises(core.Blocked):
            self.rollback(1)

    def test_blocked_rollback_leaves_journal_protected(self):
        events.edit_animal(self.con, self.zoo, self.cow, {'name': 'Милка', 'reason': 'сверка'})
        with self.assertRaises(core.Blocked):
            self.rollback(1)
        with self.assertRaises(sqlite3.IntegrityError):
            self.con.execute('DELETE FROM milk_test')


class SettingsTest(Base):
    def test_threshold_recalculates_without_conflicts(self):
        result = config.change(self.con, self.zoo, 'milk_max_kg',
                               {'value': 120, 'confirmed': True, 'reason': 'инструкция'})
        self.assertEqual(result['recalculated'], 1)
        self.assertEqual(self.value("SELECT milk_kg FROM milk_test WHERE test_date = '2023-05-10'"), 99.9)
        report = self.load(service_book())
        self.assertFalse(report['sheets']['Контрольные дойки'].get('conflict'))

    def test_milk_hold_rule(self):
        config.change(self.con, self.vet, 'milk_hold_from_last_dose', {'value': False, 'reason': 'решение ветслужбы'})
        self.assertEqual(self.value('SELECT milk_hold_until FROM treatment'), '2023-06-07')

    def test_bad_values(self):
        for value in (-1, 'много', 0):  # 0 — не выше нижней границы
            with self.assertRaises(core.Invalid):
                config.change(self.con, self.zoo, 'milk_max_kg', {'value': value, 'reason': 'r'})
        with self.assertRaises(core.Invalid):
            config.change(self.con, self.zoo, 'milk_max_kg', {'value': 70, 'reason': ''})

    def test_unconfirmed_vaccination_interval_is_only_informational(self):
        config.change(self.con, self.zoo, 'as_of_date', {'value': '2024-12-01', 'reason': 'проверка'})
        severities = lambda: {r[0] for r in self.con.execute(
            "SELECT severity FROM dq_issue WHERE rule = 'VT-04' AND status = 'open' AND ref LIKE '%ящура'")}
        self.assertEqual(severities(), {'info'})
        config.change(self.con, self.vet, 'interval:Вакцинация против ящура',
                      {'value': 182, 'confirmed': True, 'reason': 'план ветслужбы'})
        self.assertEqual(severities(), {'gap'})


class MigrationTest(unittest.TestCase):
    def test_database_of_previous_version_is_upgraded(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'old.db'
            old = sqlite3.connect(path)
            old.executescript((Path(db.__file__).parent / 'schema.sql').read_text(encoding='utf-8'))
            old.executescript("""
                INSERT INTO app_user VALUES (1, 'import', 'admin');
                INSERT INTO audit_log (user_id, role, entity, entity_id, action, new_values, channel)
                  VALUES (1, 'admin', 'milk_test', 5, 'insert', '{"id": 5, "animal_id": 42}', 'import');
                CREATE TRIGGER audit_frozen_update BEFORE UPDATE ON audit_log
                  BEGIN SELECT RAISE(ABORT, 'frozen'); END;""")
            old.close()
            for _ in range(2):  # повторный запуск ничего не ломает
                con = db.connect(path)
                self.assertEqual(con.execute('PRAGMA user_version').fetchone()[0], len(migrations.MIGRATIONS))
                self.assertEqual(con.execute('SELECT user_name FROM audit_log').fetchone()[0], 'import')
                self.assertEqual(con.execute('SELECT animal_id FROM audit_log').fetchone()[0], 42)
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute('UPDATE audit_log SET animal_id = 1')
                con.close()


if __name__ == '__main__':
    unittest.main()
