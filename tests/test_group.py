"""Групповой ввод: права, проверка списка, «все или никто», журнал, повторная отправка и отмена."""
import datetime as dt
import unittest
from pathlib import Path

from passport.service import core, events, group, records
from tests.test_service import Base

WEB = Path(__file__).resolve().parent.parent / 'passport' / 'web'
read = lambda name: (WEB / name).read_text(encoding='utf-8')
TODAY = dt.date.today().isoformat()


class GroupTest(Base):
    def setUp(self):
        super().setUp()
        # три коровы в одной группе
        self.herd = [self.cow]
        for inv in ('901', '902'):
            self.con.execute("""INSERT INTO session_ctx SELECT 1, id, 'api', NULL, 'тест' FROM app_user
                WHERE login = 'zoo'""")
            animal = self.con.execute("""INSERT INTO animal (sex, birth_date, record_state, origin, source)
                VALUES ('F', '2021-01-01', 'active', 'собственного воспроизводства', 'manual')""").lastrowid
            self.con.execute("""INSERT INTO animal_identifier (animal_id, kind, value, raw_value, valid_from, source)
                VALUES (?, 'INV', ?, ?, '2021-01-01', 'manual')""", (animal, inv, inv))
            self.con.execute('DELETE FROM session_ctx')
            events.add_event(self.con, self.zoo, animal, 'movement', {'date': '2023-04-01', 'to_group': 'Раздой'})
            self.herd.append(animal)
        names = [p['name'] for p in group.options(self.con, self.vet)['procedures']]
        self.vaccine = next(n for n in names if n.startswith('Вакцинация'))
        self.research = next(n for n in names if not n.startswith('Вакцинация'))
        self.before = self.count('vet_procedure')

    def data(self, ids=None, **changes):
        ids = self.herd if ids is None else ids
        return {'group': 'Раздой', 'type': self.vaccine, 'date': TODAY, 'product': 'Вакцина', 'series': 'S-1',
                'animal_ids': ids, 'expected_count': len(ids), 'request_id': 'request-0001', **changes}

    def save(self, user=None, **changes):
        return group.save(self.con, user or self.vet, self.data(**changes))

    def listing(self, kind=None):
        found = group.animals(self.con, self.vet, 'Раздой', kind or self.vaccine, TODAY)['items']
        return {a['animal_id']: a for a in found}

    def test_only_vet_enters(self):
        for user in (self.zoo, self.oper, self.boss):
            with self.assertRaises(core.Forbidden, msg=user.role):
                self.save(user)
            with self.assertRaises(core.Forbidden):
                group.animals(self.con, user, 'Раздой', self.vaccine, TODAY)
        for user in (self.zoo, self.oper):
            with self.assertRaises(core.Forbidden):
                group.recent(self.con, user)
        self.assertEqual(self.count('vet_procedure'), self.before)

    def test_each_animal_gets_record_and_audit(self):
        audit = self.value("SELECT coalesce(max(id), 0) FROM audit_log")
        result = self.save(ids=self.herd[:2])
        self.assertEqual((result['entry']['total'], result['entry']['active'], result['repeated']), (2, 2, False))
        self.assertEqual(self.count('vet_procedure'), self.before + 2)
        log = self.con.execute("""SELECT animal_id, user_id, channel, reason, action FROM audit_log
            WHERE id > ? AND entity = 'vet_procedure' ORDER BY animal_id""", (audit,)).fetchall()
        self.assertEqual([r['animal_id'] for r in log], sorted(self.herd[:2]))
        for r in log:
            self.assertEqual((r['user_id'], r['channel'], r['action']), (self.vet.id, 'ui', 'insert'))
            self.assertIn('Групповой ввод', r['reason'])
        self.assertEqual(self.value("SELECT count(*) FROM vet_procedure WHERE series = 'S-1' AND result = 'NA'"), 2)

    def test_repeat_does_not_duplicate(self):
        self.save()
        again = self.save()
        self.assertTrue(again['repeated'])
        self.assertEqual(self.count('vet_procedure'), self.before + 3)
        self.assertEqual(self.count('group_entry'), 1)

    def test_all_or_nothing(self):
        events.add_event(self.con, self.vet, self.herd[2], 'vet_procedure',
                         {'date': TODAY, 'type': self.vaccine, 'result': 'NA'})
        with self.assertRaises(core.Blocked) as caught:
            self.save()
        self.assertIn('№ 902', caught.exception.details[0])
        self.assertEqual(self.count('vet_procedure'), self.before + 1)
        self.assertEqual((self.count('group_entry'), self.count('group_entry_item')), (0, 0))

    def test_moved_or_unknown_animal_blocks_everything(self):
        events.add_event(self.con, self.zoo, self.herd[1], 'movement', {'date': TODAY, 'to_group': 'Сухостой'})
        with self.assertRaises(core.Blocked):
            self.save()
        with self.assertRaises(core.NotFound):
            self.save(ids=[self.herd[0], 999999], request_id='request-0002')
        self.assertEqual(self.count('vet_procedure'), self.before)

    def test_list_marks_who_cannot_be_chosen(self):
        self.save(ids=self.herd[:1])
        found = self.listing()
        self.assertEqual(set(found), set(self.herd))
        self.assertIn('уже записано', found[self.cow]['blocked'])
        self.assertIsNone(found[self.herd[1]]['blocked'])
        old = group.animals(self.con, self.vet, 'Раздой', self.vaccine, '2020-06-01')['items']
        self.assertTrue(all('родилось позже' in a['blocked'] for a in old if a['animal_id'] != self.cow))

    def test_input_checks(self):
        bad = [dict(ids=[]), dict(ids=[self.cow, self.cow]), dict(expected_count=2), dict(series=''),
               dict(type='Выдуманное'), dict(date='2999-01-01'), dict(request_id='x'),
               dict(results={str(self.cow): 'NEG'}),
               dict(type=self.research, result=None), dict(type=self.research, result='POS'),
               dict(type=self.research, result='NEG', results={'999': 'POS'})]
        for changes in bad:
            with self.assertRaises(core.Invalid, msg=changes):
                self.save(**changes)
        self.assertEqual(self.count('vet_procedure'), self.before)

    def test_positive_only_for_marked_animal(self):
        self.save(type=self.research, result='NEG', results={str(self.herd[1]): 'POS'})
        results = dict(self.con.execute('SELECT animal_id, result FROM vet_procedure WHERE type = ? AND date = ?',
                                        (self.research, TODAY)).fetchall())
        self.assertEqual([results[i] for i in self.herd], ['NEG', 'POS', 'NEG'])
        flagged = {r[0] for r in self.con.execute("SELECT animal_id FROM dq_issue WHERE rule = 'VT-01' AND status = 'open'")}
        self.assertIn(self.herd[1], flagged)

    def test_cancel_whole_operation(self):
        entry = self.save()['entry']['id']
        with self.assertRaises(core.Invalid):
            group.cancel(self.con, self.vet, entry, {})
        for user in (self.zoo, self.oper):
            with self.assertRaises(core.Forbidden):
                group.cancel(self.con, user, entry, {'reason': 'x'})
        result = group.cancel(self.con, self.vet, entry, {'reason': 'не та серия'})
        self.assertEqual((result['removed'], result['kept']), (3, 0))
        self.assertEqual(self.count('vet_procedure'), self.before)
        self.assertEqual(self.value("SELECT count(*) FROM reversal WHERE record_type = 'vet_procedure'"), 3)
        state = group.recent(self.con, self.vet)['items'][0]
        self.assertEqual((state['active'], state['can_cancel']), (0, False))
        with self.assertRaises(core.Invalid):
            group.cancel(self.con, self.vet, entry, {'reason': 'повторно'})

    def test_cancel_keeps_corrected_and_foreign_records(self):
        entry = self.save()['entry']['id']
        ids = [r[0] for r in self.con.execute('SELECT record_id FROM group_entry_item ORDER BY animal_id')]
        records.edit(self.con, self.vet, 'vet_procedure', ids[0], {'series': 'S-2', 'reason': 'сверили'})
        records.cancel(self.con, self.vet, 'vet_procedure', ids[2], {'reason': 'не обрабатывали'})
        events.add_event(self.con, self.vet, self.cow, 'vet_procedure',  # может занять освободившийся номер
                         {'date': '2024-01-01', 'type': self.vaccine, 'result': 'NA'})
        state = group.recent(self.con, self.boss)['items'][0]
        self.assertEqual((state['active'], state['edited'], state['can_cancel']), (2, 1, True))
        result = group.cancel(self.con, self.boss, entry, {'reason': 'проверка руководителя'})
        self.assertEqual((result['removed'], result['kept']), (1, 1))
        self.assertEqual(self.count('vet_procedure'), self.before + 2)  # исправленная и отдельная


class InterfaceTest(unittest.TestCase):
    def test_screen_is_wired(self):
        page, app, script = read('index.html'), read('app.js'), read('group.js')
        self.assertIn("['group', 'Группа', '#/group']", app)  # переключатель внутри «Внести»
        self.assertIn('src="group.js"', page)
        self.assertIn("group: ['group', () => groupPage()]", app)
        for part in ('Проверьте перед сохранением', 'expected_count', 'request_id', 'Подтверждаю положительные'):
            self.assertIn(part, script)


if __name__ == '__main__':
    unittest.main()
