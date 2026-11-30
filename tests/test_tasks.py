"""«Задачи на сегодня» и отчёт по маститу: расчёты, права ролей, интерфейс."""
import datetime as dt
import json
import unittest
from pathlib import Path

from passport import analytics
from passport.analytics import mastitis
from passport.service import core, events, tasks
from tests.test_service import Base

WEB = Path(__file__).resolve().parent.parent / 'passport' / 'web'
read = lambda name: (WEB / name).read_text(encoding='utf-8')


def ago(days):
    return (dt.date.today() - dt.timedelta(days=days)).isoformat()


class Case(Base):
    def event(self, user, kind, animal=None, **data):
        return events.add_event(self.con, user, animal or self.cow, kind, data)

    def mastitis(self, days, hold=3, quarter='п/л'):
        self.event(self.vet, 'health', date=ago(days), diagnosis='Мастит', udder_quarter=quarter, drug='X',
                   course_days=1, milk_hold_days=hold)

    def blocks(self, user):
        return {b['key']: b for b in tasks.today(self.con, user)['blocks']}

    def ids(self, user, key):
        return [i['animal_id'] for i in self.blocks(user)[key]['items']]


class TasksTest(Case):
    def test_blocks_follow_role(self):
        self.assertEqual(list(self.blocks(self.zoo)), ['hold', 'positive', 'pregnancy', 'calving'])
        self.assertEqual(list(self.blocks(self.vet)), ['hold', 'positive', 'treatment', 'mastitis'])
        self.assertEqual(list(self.blocks(self.oper)), ['hold', 'positive', 'pregnancy', 'calving'])
        self.assertEqual(list(self.blocks(self.boss)),
                         ['hold', 'positive', 'treatment', 'pregnancy', 'calving', 'mastitis'])

    def test_milk_hold_is_visible_to_all_without_diagnosis(self):
        self.mastitis(1, hold=10)
        for user in (self.zoo, self.vet, self.oper, self.boss):
            item = next(i for i in self.blocks(user)['hold']['items'] if i['animal_id'] == self.cow)
            self.assertEqual(item['state'], 'critical', user.role)
            self.assertIn('Не сдавать по', item['detail'])
            self.assertEqual('Мастит' in item['detail'], user.role in ('vet', 'manager'), user.role)

    def test_health_details_do_not_leak(self):
        self.mastitis(40)
        self.mastitis(1)
        for user in (self.zoo, self.oper):
            self.assertNotIn('астит', json.dumps(tasks.today(self.con, user), ensure_ascii=False), user.role)

    def test_pregnancy_check_then_calving(self):
        self.event(self.zoo, 'insemination', date=ago(270), bull_id=self.value('SELECT id FROM bull LIMIT 1'))
        self.assertIn(self.cow, self.ids(self.zoo, 'pregnancy'))
        self.assertNotIn(self.cow, self.ids(self.zoo, 'calving'))
        insemination = self.value('SELECT id FROM insemination WHERE date = ?', ago(270))
        self.event(self.zoo, 'pregnancy_check', date=ago(200), insemination_id=insemination, result='PREGNANT')
        self.assertNotIn(self.cow, self.ids(self.zoo, 'pregnancy'))
        item = next(i for i in self.blocks(self.zoo)['calving']['items'] if i['animal_id'] == self.cow)
        self.assertIn('через 10 дн.', item['detail'])

    def test_buttons_only_for_scenarios_of_the_role(self):
        self.assertEqual(self.blocks(self.zoo)['pregnancy']['action']['scenario'], 'pregnancy_check')
        self.assertIsNone(self.blocks(self.zoo)['calving']['action'])
        self.assertEqual(self.blocks(self.oper)['calving']['action']['scenario'], 'calving')
        self.assertIsNone(self.blocks(self.oper)['pregnancy']['action'])
        self.assertEqual(self.blocks(self.vet)['treatment']['action']['scenario'], 'recovery')
        self.assertTrue(all(b['action'] is None for b in self.blocks(self.boss).values()))

    def test_open_treatment_until_recovery(self):
        self.mastitis(2)
        self.assertIn(self.cow, self.ids(self.vet, 'treatment'))
        case = self.value('SELECT max(id) FROM health_case')
        self.event(self.vet, 'recovery', case_id=case, date=ago(0), confirm_shorter=True)
        self.assertNotIn(self.cow, self.ids(self.vet, 'treatment'))

    def test_operator_sees_only_own_zone(self):
        self.con.execute("DELETE FROM user_group")
        outsider = core.get_user(self.con, 'oper')
        self.con.execute("DELETE FROM audit_log WHERE user_id = ?", (outsider.id,))
        self.mastitis(1, hold=10)
        self.assertNotIn(self.cow, [i['animal_id'] for b in tasks.today(self.con, outsider)['blocks'] for i in b['items']])

    def test_reading_changes_nothing(self):
        self.mastitis(1)
        before = self.count('audit_log'), self.count('dq_issue')
        for user in (self.zoo, self.vet, self.oper, self.boss):
            tasks.today(self.con, user)
        self.assertEqual((self.count('audit_log'), self.count('dq_issue')), before)


class MastitisTest(Case):
    def report(self, user):
        return analytics.run(self.con, user, 'mastitis')

    def row(self, report):
        return dict(zip(report['columns'], next(r for r in report['rows'] if r[0]['animal_id'] == self.cow)))

    def test_module_replaces_placeholder(self):
        self.assertEqual([m['id'] for m in analytics.listing()], ['mastitis'])

    def test_close_records_are_one_episode(self):
        earlier = next((s['total'] for s in mastitis.summary(self.con) if s['animal_id'] == self.cow), None)
        self.assertIsNone(earlier)  # записи из тестовой книги старше года и в период не входят
        old = len(mastitis._episodes(mastitis._cases(self.con).get(self.cow, [])))
        self.mastitis(100, quarter='п/л')
        self.mastitis(95, quarter='з/п')  # через 5 дней — тот же случай
        self.assertEqual(self.report(self.boss)['rows'], [])
        self.mastitis(20)
        row = self.row(self.report(self.boss))
        self.assertEqual((row['Случаев за период'], row['Всего случаев'], row['Четверти']), (2, old + 2, 'з/п, п/л'))

    def test_hold_days_are_not_counted_twice_and_losses_use_cow_yield(self):
        self.event(self.oper, 'milk_test', date=ago(60), milk_kg=20)
        self.mastitis(40, hold=4)   # дни: -40 … -36
        self.mastitis(38, hold=4)   # дни: -38 … -34, пересекаются
        self.mastitis(10, hold=2)   # дни: -10 … -8
        report = self.report(self.boss)
        row = self.row(report)
        self.assertEqual(row['Дней ожидания'], 10)
        self.assertEqual(row['Оценка потерь, л'], 200)
        self.assertEqual(report['money']['litres'], 200)

    def test_dry_cow_loses_no_milk(self):
        self.event(self.zoo, 'movement', date=ago(50), to_group='Сухостой')
        self.mastitis(40, hold=4)
        self.mastitis(10, hold=2)
        self.assertEqual(self.report(self.boss)['money']['litres'], 0)

    def test_roles_see_only_their_sections(self):
        self.event(self.oper, 'milk_test', date=ago(60), milk_kg=20, scc=500)
        self.event(self.oper, 'milk_test', date=ago(30), milk_kg=20, scc=700)
        self.mastitis(40)
        self.mastitis(10)
        zoo = self.report(self.zoo)
        text = json.dumps(zoo, ensure_ascii=False)
        self.assertNotIn('Случаев', text)
        self.assertNotIn('Дней ожидания', text)
        self.assertIsNone(zoo.get('money'))
        self.assertEqual(self.row(zoo)['СК, тыс./мл'], 700)
        boss = self.row(self.report(self.boss))
        self.assertEqual(boss['Последние СК, тыс./мл'], 700)
        vet = mastitis.run(self.con, self.vet)  # ветврачу раздел аналитики закрыт, но данные дойки не отдаются и так
        self.assertNotIn('Оценка потерь, л', vet['columns'])
        self.assertIsNone(vet['money'])

    def test_title_matches_what_the_role_sees(self):
        self.assertEqual(self.report(self.zoo)['title'], mastitis.SOMATIC_TITLE)
        self.assertNotIn('потери', self.report(self.zoo)['title'])
        self.assertEqual(self.report(self.boss)['title'], mastitis.MODULE['title'])

    def test_explanations_are_collapsed(self):
        boss, zoo = self.report(self.boss), self.report(self.zoo)
        self.assertEqual((len(boss['notes']), len(zoo['notes'])), (1, 1))  # на виду одна короткая строка
        self.assertTrue(any('Оценка потерь' in line for line in boss['how']))
        self.assertTrue(any('200' in line for line in zoo['how']))

    def test_empty_base_gives_empty_report(self):
        self.assertEqual(self.report(self.boss)['rows'], [])


class InterfaceTest(unittest.TestCase):
    def test_screen_is_wired(self):
        page, app = read('index.html'), read('app.js')
        self.assertIn('href="#/today" data-page="today"', page)
        self.assertIn('src="today.js"', page)
        self.assertIn("today: ['today', () => todayPage()]", app)
        self.assertIn("? '#/fast' : '#/today'", app)
        self.assertIn('#/fast/${item.animal_id}/${action.scenario}', read('today.js'))
        self.assertIn('memory.preset', read('fast.js'))
        self.assertIn('src="analytics.js"', page)
        self.assertIn('overview.tabs.length > 1', read('analytics.js'))
        self.assertIn("'Как считается'", read('analytics.js'))


if __name__ == '__main__':
    unittest.main()
