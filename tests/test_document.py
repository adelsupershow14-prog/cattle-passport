"""Выписка из паспорта и полная хронология."""
import datetime as dt
import sqlite3

from passport.service import core, document, events, queries, review
from tests.test_service import Base


class DocumentTest(Base):
    def issue(self, user=None, **data):
        return document.issue(self.con, user or self.boss, self.cow, {'purpose': 'Продажа', **data})

    def test_contains_origin_health_and_remarks(self):
        doc = self.issue(recipient='КХ «Пример»')
        self.assertEqual((doc['purpose'], doc['recipient'], doc['issued_by'], doc['intact']),
                         ('Продажа', 'КХ «Пример»', 'boss', True))
        c = doc['content']
        self.assertEqual((c['animal']['inj'], c['animal']['inv']), ('KZT100000001', '1'))
        self.assertEqual([x['type'] for x in c['health']['positive']], ['Лейкоз'])
        self.assertEqual(c['health']['treatments'][0]['drug'], 'Мастиет форте')
        self.assertEqual(len(c['calvings'][0]['calves']), 2)
        self.assertEqual(c['unlinked_vet_rows'], 1)  # строка ветжурнала только с кличкой
        self.assertTrue(c['movements'] and c['lactations'] and c['inseminations'])

    def test_calf_shows_mother(self):
        calf = self.value("SELECT id FROM animal WHERE inj = 'KZT100000003'")
        c = document.issue(self.con, self.vet, calf, {'purpose': 'Внутренний учёт'})['content']
        self.assertEqual(c['origin']['dam']['inj'], 'KZT100000001')
        self.assertEqual(c['state']['status'], 'выбыло')
        self.assertTrue(c['animal']['restored'])

    def test_waived_flag_does_not_hide_positive_result(self):
        issue = self.value("SELECT id FROM dq_issue WHERE rule = 'VT-01'")
        review.decide_issue(self.con, self.vet, issue, {'action': 'waive', 'comment': 'перепроверено'})
        health = self.issue()['content']['health']
        self.assertEqual((len(health['positive']), health['waived']), (1, ['перепроверено']))

    def test_current_hold_is_reported(self):
        today = dt.date.today()
        events.add_event(self.con, self.vet, self.cow, 'health', {
            'date': today.isoformat(), 'diagnosis': 'Кетоз', 'drug': 'X', 'course_days': 1, 'milk_hold_days': 3})
        self.assertEqual(self.issue()['content']['health']['hold_until'],
                         (today + dt.timedelta(days=3)).isoformat())

    def test_snapshot_does_not_change_and_cannot_be_edited(self):
        first = self.issue()
        events.edit_animal(self.con, self.zoo, self.cow, {'name': 'Милка', 'reason': 'сверка'})
        again = document.get(self.con, self.vet, first['id'])
        self.assertEqual((again['content']['animal']['name'], again['checksum'], again['intact']),
                         ('Зорька', first['checksum'], True))
        second = self.issue()
        self.assertNotEqual(second['number'], first['number'])
        for sql in ("UPDATE passport_issue SET snapshot = '{}'", 'DELETE FROM passport_issue'):
            with self.assertRaises(sqlite3.IntegrityError):
                self.con.execute(sql)
        self.assertEqual(len(document.listing(self.con, self.boss, self.cow)['items']), 2)

    def test_only_vet_and_manager(self):
        number = self.issue(self.vet)['id']
        for user in (self.zoo, self.oper):
            for call in (lambda: self.issue(user), lambda: document.get(self.con, user, number),
                         lambda: document.listing(self.con, user, self.cow)):
                with self.assertRaises(core.Forbidden):
                    call()
        with self.assertRaises(core.Invalid):
            self.issue(purpose='другое')

    def test_timeline_starts_with_birth_for_every_role(self):
        for user in (self.zoo, self.vet, self.oper, self.boss):
            timeline = queries.passport(self.con, user, self.cow)['timeline']
            self.assertEqual((timeline[-1]['event'], timeline[-1]['date']), ('Рождение', '2020-01-01'), user.role)
