"""Быстрое внесение: заболевание и выздоровление, роли, защита от ошибок."""
import datetime as dt
import uuid

from passport.service import config, core, fast, queries, records
from tests.test_service import Base, service_book

TODAY = dt.date.today()


def day(offset):
    return (TODAY + dt.timedelta(days=offset)).isoformat()


class FastBase(Base):
    def send(self, user, scenario, request_id=None, expected_inv='1', animal=None, **data):
        return fast.save(self.con, user, {
            'scenario': scenario, 'animal_id': animal or self.cow, 'expected_inv': expected_inv,
            'request_id': request_id or str(uuid.uuid4()), 'data': data})

    def sick(self, **extra):
        data = dict(date=day(-2), diagnosis='Кетоз', drug='Пропиленгликоль', course_days=3, milk_hold_days=4,
                    note='вялая, плохо ест')
        return self.send(self.vet, 'health', **{**data, **extra})

    def case_id(self):
        return self.value('SELECT max(id) FROM health_case')

    def open_hold_flags(self):
        return [r[0] for r in self.con.execute("""SELECT message FROM dq_issue WHERE animal_id = ? AND rule = 'VT-03'
            AND status = 'open' AND message LIKE ?""", (self.cow, f'%{TODAY.year}%'))]


class DiseaseTest(FastBase):
    """Ветврач фиксирует заболевание коровы."""

    def test_saved_flags_and_journal(self):
        self.assertEqual(fast.card(self.con, self.vet, self.cow)['cases'], [])  # старый случай из файла не активен
        result = self.sick()
        row = self.con.execute("""SELECT h.date, r.name, t.drug, t.course_days, t.milk_hold_days, t.milk_hold_until,
            t.comment, t.vet, h.source, h.recovered_on FROM treatment t JOIN health_case h ON h.id = t.case_id
            JOIN ref_item r ON r.id = h.diagnosis_id WHERE t.id = ?""", (result['entry']['record']['id'],)).fetchone()
        until = day(-2 + 2 + 4)  # последний день курса + ожидание
        self.assertEqual(tuple(row), (day(-2), 'Кетоз', 'Пропиленгликоль', 3, 4, until, 'вялая, плохо ест', 'vet',
                                      'manual', None))
        card = result['card']
        self.assertEqual((card['vet']['status'], card['hold']), ('risk', {'active': True, 'until': until}))
        self.assertEqual([c['raw_text'] for c in card['cases']], ['Кетоз'])
        self.assertTrue(any(until in m for m in self.open_hold_flags()))
        entries = queries.history(self.con, self.vet, self.cow)['items']
        treatment = next(e for e in entries if e['entity'] == 'treatment')
        self.assertEqual((treatment['user_name'], treatment['role'], treatment['action'], treatment['reason']),
                         ('vet', 'vet', 'insert', 'Быстрое внесение'))
        self.assertIn({'field': 'milk_hold_until', 'old': None, 'new': until}, treatment['changes'])
        self.assertTrue(treatment['occurred_at'])

    def test_repeated_send_creates_one_record(self):
        first = self.sick(request_id='same-request-1')
        second = self.sick(request_id='same-request-1')
        self.assertTrue(second['repeated'])
        self.assertEqual(first['entry']['record'], second['entry']['record'])
        self.assertEqual(self.value("SELECT count(*) FROM treatment WHERE source = 'manual'"), 1)

    def test_wrong_cow_wrong_role_and_bad_data_save_nothing(self):
        before = (self.value('SELECT count(*) FROM audit_log'), self.value('SELECT count(*) FROM fast_entry'))
        with self.assertRaises(core.Blocked):
            self.sick(expected_inv='555')
        for user in (self.zoo, self.oper, self.boss):
            with self.assertRaises(core.Forbidden):
                self.send(user, 'health', date=day(0), diagnosis='Кетоз', drug='X', course_days=1, milk_hold_days=0)
        for bad in ({'drug': ''}, {'diagnosis': 'грипп'}, {'date': day(1)}, {'milk_hold_days': ''},
                    {'course_days': 0}, {'animal': 10 ** 9}):
            with self.assertRaises(core.ServiceError, msg=bad):
                self.sick(**bad)
        self.assertEqual((self.value('SELECT count(*) FROM audit_log'),
                          self.value('SELECT count(*) FROM fast_entry')), before)

    def test_undo_last_entry(self):
        entry = self.sick()['entry']
        records.cancel(self.con, self.vet, entry['record']['type'], entry['record']['id'], {'reason': 'не та корова'})
        self.assertEqual(fast.recent(self.con, self.vet)['items'][0]['state'], 'отменена')
        self.assertEqual(self.open_hold_flags(), [])
        self.assertEqual(fast.card(self.con, self.vet, self.cow)['cases'], [])


class RecoveryTest(FastBase):
    """Ветврач закрывает лечение: статус, ожидание по молоку, журнал."""

    def setUp(self):
        super().setUp()
        self.sick()
        self.planned = day(4)

    def recover(self, **data):
        return self.send(self.vet, 'recovery', **{'case_id': self.case_id(), 'date': day(0), **data})

    def treatment(self):
        return tuple(self.con.execute("""SELECT h.recovered_on, t.milk_hold_until, t.hold_override FROM treatment t
            JOIN health_case h ON h.id = t.case_id WHERE h.id = ?""", (self.case_id(),)).fetchone())

    def test_close_keeps_calculated_hold(self):
        result = self.recover()
        self.assertEqual(self.treatment(), (day(0), self.planned, None))
        self.assertEqual(result['card']['cases'], [])
        self.assertEqual(result['card']['hold'], {'active': True, 'until': self.planned})
        self.assertTrue(self.open_hold_flags())  # выздоровела, но молоко ещё нельзя

    def test_shorter_hold_needs_confirmation_and_updates_flags(self):
        with self.assertRaises(core.Invalid):
            self.recover(hold_until=day(-1))
        self.assertEqual(self.treatment(), (None, self.planned, None))  # ничего не изменилось
        result = self.recover(hold_until=day(-1), confirm_shorter=True, note='анализ чистый')
        self.assertEqual(self.treatment(), (day(0), day(-1), day(-1)))
        # остаётся только напоминание о незакрытом случае 2023 года из файла
        self.assertEqual(result['card']['hold'], {'active': False, 'until': '2023-06-09'})
        self.assertEqual(self.open_hold_flags(), [])
        history = queries.history(self.con, self.vet, self.cow)['items']
        case = next(e for e in history if e['entity'] == 'health_case' and e['action'] == 'update')
        self.assertIn({'field': 'recovered_on', 'old': None, 'new': day(0)}, case['changes'])
        hold = next(e for e in history if e['entity'] == 'treatment' and e['action'] == 'update')
        self.assertIn({'field': 'milk_hold_until', 'old': self.planned, 'new': day(-1)}, hold['changes'])
        self.assertEqual((hold['user_name'], hold['role']), ('vet', 'vet'))
        self.assertIn('Выздоровление', {e['event'] for e in queries.passport(self.con, self.vet, self.cow)['timeline']})

    def test_longer_hold_survives_rule_change_and_reimport(self):
        self.recover(hold_until=day(10))
        config.change(self.con, self.vet, 'milk_hold_extra_days', {'value': 3, 'reason': 'проверка'})
        self.assertEqual(self.treatment()[1], day(10))
        self.load(service_book())
        self.assertEqual(self.treatment(), (day(0), day(10), day(10)))

    def test_cannot_close_twice_or_before_start(self):
        with self.assertRaises(core.Invalid):
            self.recover(date=day(-5))
        self.recover()
        with self.assertRaises(core.Invalid):
            self.recover()
        with self.assertRaises(core.Invalid):  # новое лечение не добавляется в закрытый случай
            self.sick(drug='Другой')

    def test_edit_and_undo_recovery(self):
        entry = self.recover(hold_until=day(10))['entry']
        rid = entry['record']['id']
        records.edit(self.con, self.vet, 'recovery', rid, {'hold_until': day(8), 'confirm_shorter': True, 'reason': 'уточнение'})
        self.assertEqual(self.treatment()[1], day(8))
        self.assertEqual(fast.recent(self.con, self.vet)['items'][0]['state'], 'исправлена')
        with self.assertRaises(core.Forbidden):
            records.cancel(self.con, self.zoo, 'recovery', rid, {'reason': 'x'})
        records.cancel(self.con, self.vet, 'recovery', rid, {'reason': 'ещё болеет'})
        self.assertEqual(self.treatment(), (None, self.planned, None))
        self.assertEqual(fast.recent(self.con, self.vet)['items'][0]['state'], 'отменена')
        self.assertEqual(len(fast.card(self.con, self.vet, self.cow)['cases']), 1)


class RoleScreenTest(FastBase):
    def test_scenarios_by_role(self):
        keys = {u.role: [s['key'] for s in fast.config(self.con, u)['scenarios']]
                for u in (self.vet, self.zoo, self.oper, self.boss)}
        self.assertEqual(keys, {'vet': ['health', 'recovery', 'vet_procedure'],
                                'zootech': ['insemination', 'pregnancy_check', 'movement'],
                                'operator': ['calving', 'milk_test'], 'manager': []})

    def test_card_hides_vet_details_but_shows_hold(self):
        self.sick()
        for user in (self.zoo, self.oper):
            card = fast.card(self.con, user, self.cow)
            self.assertNotIn('cases', card)
            self.assertNotIn('Кетоз', str(card))
            self.assertTrue(card['hold']['active'])

    def test_search_by_number_tag_name_and_zone(self):
        for q in ('1', '0001', 'KZT100000001', 'зорька'):
            self.assertIn(self.cow, [a['animal_id'] for a in fast.search(self.con, self.vet, q)['items']], q)
        self.assertEqual([a['animal_id'] for a in fast.search(self.con, self.oper, 'KZT')['items']], [self.cow])
        self.assertEqual(fast.search(self.con, self.vet, "' OR 1=1 --")['items'], [])

    def test_operator_and_zootech_entries_and_manager_control(self):
        self.send(self.oper, 'milk_test', date=day(0), milk_kg='22,5')
        self.send(self.zoo, 'movement', date=day(0), to_group='Дойное 1')
        items = fast.recent(self.con, self.boss)['items']
        self.assertEqual([i['author'] for i in items], ['zoo', 'oper'])
        self.assertEqual([i['author'] for i in fast.recent(self.con, self.oper)['items']], ['oper'])
        with self.assertRaises(core.Forbidden):
            self.send(self.oper, 'movement', date=day(0), to_group='Раздой')
