"""Тесты на маленькой вымышленной книге: python -B -m unittest -v"""
import copy
import sqlite3
import unittest

from passport import db, importer, normalize as n

COW, OLD, NEW_CALF = 'KZT100000001', 'KZT100000002', 'KZT100000003'


def sheet(name, *records):
    columns = importer.SHEETS[name]
    return [(i, {c: r.get(c) for c in columns}) for i, r in enumerate(records, 2)]


def animal(inv, inj, dob, **kw):
    return {'Инв. №': inv, 'ИНЖ': inj, 'Пол': 'тёлка', 'Порода': 'голшт.', 'Дата рождения': dob,
            'Происхождение': 'импорт, Германия', 'Статус': 'в стаде', **kw}


def calf(inv, sex, note=None):
    return {'Дата отёла': '10.03.2023', 'Инв. № коровы': 1, '№ лактации': 1, 'Ход отёла': 'лёгкий',
            'Пол телёнка': sex, 'Инв. № телёнка': inv, 'Примечание': note}


def book():
    return {
        'Быки': sheet('Быки', {'Код': 'KZ-HO-0418', 'Кличка': 'Арлан', 'Порода': 'Голштинская'}),
        'Реестр': sheet('Реестр',
                        animal(1, 'kzt100000001', '01.01.2020', Кличка='Зорька'),
                        # номер 5 повторно выдан животному, рождённому после продажи телёнка
                        animal(5, OLD, '2024-05-01')),
        'Отёлы': sheet('Отёлы', calf(5, 'б', 'двойня'), calf(None, 'т', 'двойня, не выжил')),
        'Выбытие': sheet('Выбытие', {'Дата': '01.05.2023', 'ИНЖ': 'T100000003', 'Инв. №': 5,
                                     'Вид выбытия': 'продажа', 'Акт №': '1/23'}),
        'Осеменения': sheet('Осеменения', {'Дата': '01.06.2023', 'Инв. №': 1, 'Бык': 'АРЛАН',
                                           'Дата УЗИ': '05.07.2023', 'Результат УЗИ': 'яловая'}),
        'Контрольные дойки': sheet('Контрольные дойки',
                                   {'Animal ID': 1, 'Test date': '2023-04-10', 'Milk (kg)': '23,5', 'DIM': 31},
                                   {'Animal ID': 1, 'Test date': '2023-05-10', 'Milk (kg)': 99.9, 'DIM': 61}),
        'Ветжурнал': sheet('Ветжурнал',
                           {'Дата': '02.06.2023', 'Животное': '1 Зорька', 'Диагноз': 'Мастит (з/л четв.)',
                            'Препарат': 'Мастиет форте', 'Курс, дн.': 3, 'Ожидание по молоку, дн.': 5},
                           {'Дата': '02.06.2023', 'Животное': 'Зорька', 'Диагноз': 'Кетоз', 'Препарат': 'X'}),
        'Ветмероприятия': sheet('Ветмероприятия',
                                {'Дата': '01.06.2023', 'ИНЖ': 'KZ T1 00000001', 'Мероприятие': 'Лейкоз',
                                 'Результат': 'пол.'}),
        'Перемещения': sheet('Перемещения',
                             {'Дата': '10.03.2023', 'Инв. №': 5, 'Куда': 'Профилакторий', 'Основание': 'рождение'},
                             {'Дата': '01.06.2024', 'Инв. №': 5, 'Куда': 'Профилакторий', 'Основание': 'рождение'}),
    }


class NormalizeTest(unittest.TestCase):
    def test_dates_are_day_first(self):
        for value in ('05/04/2022', '05.04.2022', '05.04.22', '2022-04-05'):
            self.assertEqual(n.date(value), '2022-04-05')
        with self.assertRaises(n.Bad):
            n.date('31.02.2022')

    def test_inj(self):
        for value in ('kzt198581599', 'T198581599', 'KZ T1 98581599', 'КZТ198581599'):
            self.assertEqual(n.inj(value), 'KZT198581599')
        with self.assertRaises(n.Bad):
            n.inj('KZT123')


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.con = db.connect(':memory:')

    def tearDown(self):
        self.con.close()

    def load(self, data=None, commit=True):
        return importer.run_import(self.con, data or book(), 'test.xlsx', '0', commit=commit)

    def value(self, sql, *args):
        return self.con.execute(sql, args).fetchone()[0]

    def owner(self, table, where):
        return self.value(f'SELECT a.inj FROM {table} t JOIN animal a ON a.id = t.animal_id WHERE {where}')

    def test_preview_writes_nothing(self):
        report = self.load(commit=False)
        self.assertEqual(report['sheets']['Реестр']['inserted'], 2)
        for table in ('animal', 'audit_log', 'import_row', 'dq_issue', 'app_user'):
            self.assertEqual(self.value(f'SELECT count(*) FROM {table}'), 0, table)

    def test_calf_is_restored_and_reused_number_resolved_by_date(self):
        self.load()
        self.assertEqual(self.value("SELECT record_state FROM animal WHERE inj = ?", NEW_CALF), 'stub')
        self.assertEqual(self.owner('movement', "t.date = '2023-03-10'"), NEW_CALF)
        self.assertEqual(self.owner('movement', "t.date = '2024-06-01'"), OLD)

    def test_twins_are_one_calving(self):
        self.load()
        self.assertEqual(self.value('SELECT count(*) FROM calving'), 1)
        self.assertEqual(self.value('SELECT count(*) FROM calving_calf'), 2)

    def test_values_and_quarantine(self):
        report = self.load()
        self.assertEqual(self.value("SELECT milk_kg FROM milk_test WHERE test_date = '2023-04-10'"), 23.5)
        self.assertIsNone(self.value("SELECT milk_kg FROM milk_test WHERE test_date = '2023-05-10'"))
        self.assertEqual(self.value('SELECT milk_hold_until FROM treatment'), '2023-06-09')
        self.assertEqual([q[:3] for q in report['quarantine']], [('Ветжурнал', 3, 'quarantine')])
        self.assertEqual(self.value('SELECT count(*) FROM health_case'), 1)

    def test_flags(self):
        flags = self.load()['flags']
        self.assertEqual(flags['VT-01'], 1)
        self.assertEqual(flags['ML-04'], 1)
        self.assertEqual(flags['ID-05'], 1)
        self.assertEqual(flags['RP-04'], 1)
        self.assertEqual(self.value('SELECT has_critical FROM v_passport WHERE inj = ?', COW), 1)

    def test_reimport_is_idempotent(self):
        self.load()
        audit = self.value('SELECT count(*) FROM audit_log')
        report = self.load()
        for name, counts in report['sheets'].items():
            self.assertFalse(counts.get('inserted') or counts.get('updated'), (name, counts))
        self.assertEqual(self.value('SELECT count(*) FROM audit_log'), audit)

    def test_changed_source_updates_but_manual_edit_wins(self):
        self.load()
        data = copy.deepcopy(book())
        data['Реестр'][0][1]['Кличка'] = 'Звёздочка'
        self.assertEqual(self.load(data)['sheets']['Реестр']['updated'], 1)

        user = db.ensure_user(self.con, 'zoo', 'zootech')
        cow = self.value('SELECT id FROM animal WHERE inj = ?', COW)
        with db.acting(self.con, user, 'ui', reason='проверено по бирке'):
            db.update(self.con, 'animal', cow, {'name': 'Милка'})
        report = self.load(data)
        self.assertEqual(report['sheets']['Реестр']['conflict'], 1)
        self.assertEqual(self.value('SELECT name FROM animal WHERE id = ?', cow), 'Милка')

    def test_two_different_rows_with_one_key(self):
        data = book()
        first = data['Контрольные дойки'][0][1]
        data['Контрольные дойки'] += [(4, dict(first)), (5, {**first, 'Milk (kg)': 30})]
        counts = self.load(data)['sheets']['Контрольные дойки']
        self.assertEqual((counts['inserted'], counts['merged'], counts['quarantine']), (2, 1, 1))

    def test_journal_protection(self):
        self.load()
        user = db.ensure_user(self.con, 'zoo', 'zootech')
        for sql in ('DELETE FROM animal', 'DELETE FROM audit_log', "UPDATE audit_log SET reason = 'x'",
                    "UPDATE milk_test SET milk_kg = 1"):  # без подписи пользователя
            with self.assertRaises(sqlite3.IntegrityError, msg=sql):
                self.con.execute(sql)
        with db.acting(self.con, user, 'ui'):  # без причины
            with self.assertRaises(sqlite3.IntegrityError):
                self.con.execute("UPDATE milk_test SET milk_kg = 1")


if __name__ == '__main__':
    unittest.main()
