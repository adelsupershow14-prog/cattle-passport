"""Вкладки аналитики: пять профилей, закрытые поля, пороги, выбытие и анализатор факторов."""
import datetime as dt
import json
import unittest
from pathlib import Path

from passport import db, flags
from passport.analytics import dashboard, factors, scope
from passport.analytics.data import Data
from passport.service import auth, config, core, queries
from tests.test_service import Base

WEB = Path(__file__).resolve().parent.parent / 'passport' / 'web'
DIAGNOSIS = 'Мастит'
SECRET_REASON = 'хронический мастит'
FIRST, SECOND = '2026-09-01', '2026-10-01'
END = '2026-10-20'


class Herd(Base):
    """Небольшое стадо с известными числами: две контрольные дойки, болезнь, отёл, выбытие и падёж."""

    def setUp(self):
        super().setUp()
        self.milker = self.operator('milker', 'Раздой', 'Дойное 1')
        self.nurse = self.operator('nurse', 'Родильное', 'Сухостой')
        self.users = {'manager': self.boss, 'zootech': self.zoo, 'vet': self.vet, 'milking': self.milker,
                      'maternity': self.nurse}
        with core.transaction(self.con):
            with db.acting(self.con, self.zoo.id, 'ui', reason='тест'):
                self.cows = [self.animal(i, 'Раздой') for i in range(20)]
                for i, cow in enumerate(self.cows):
                    self.milk(cow, FIRST, 30, 100)
                    self.milk(cow, SECOND, 20 if i < 10 else 30, 500 if i < 12 else 100)
                for cow in self.cows[:4]:
                    self.sick(cow, '2026-09-15', '2026-10-25')
                for cow in self.cows[10:13]:
                    self.calve(cow, '2026-09-20')
                dry = [self.animal(100 + i, 'Сухостой') for i in range(12)]
                for i, cow in enumerate(dry[:5]):
                    self.dispose(cow, f'2026-10-{10 + i:02}', 'гибель', SECRET_REASON)
                self.dry = dry
                self.dispose(self.animal(200, 'Раздой'), '2026-10-05', 'выбраковка (продажа)', 'низкая продуктивность')
            flags.refresh(self.con)
        config.change(self.con, self.zoo, 'as_of_date', {'value': END, 'reason': 'тест'})

    # ---------- построение данных ----------

    def operator(self, login, *groups):
        uid = db.ensure_user(self.con, login, 'operator') or self.value('SELECT id FROM app_user WHERE login = ?', login)
        for group in groups:
            self.con.execute('INSERT INTO user_group VALUES (?, ?)', (uid, group))
        return core.get_user(self.con, login)

    def ref(self, kind, name):
        self.con.execute('INSERT OR IGNORE INTO ref_item (kind, name) VALUES (?, ?)', (kind, name))
        return self.value('SELECT id FROM ref_item WHERE kind = ? AND name = ?', kind, name)

    def animal(self, number, group):
        animal = db.insert(self.con, 'animal', {'sex': 'F', 'birth_date': '2022-01-01', 'source': 'manual',
                                                'inj': f'KZT{900000000 + number}'})
        db.insert(self.con, 'animal_identifier', {'animal_id': animal, 'kind': 'INV', 'value': str(5000 + number),
                                                  'source': 'manual'})
        db.insert(self.con, 'movement', {'animal_id': animal, 'date': '2024-01-01', 'kind': 'entry',
                                         'to_group_id': self.ref('group', group), 'source': 'manual'})
        return animal

    def milk(self, animal, date, kg, scc):
        db.insert(self.con, 'milk_test', {'animal_id': animal, 'test_date': date, 'milk_kg': kg, 'fat_pct': 3.7,
                                          'protein_pct': 3.2, 'scc': scc, 'source': 'manual'})

    def sick(self, animal, date, until):
        case = db.insert(self.con, 'health_case', {'animal_id': animal, 'date': date, 'raw_text': DIAGNOSIS,
                                                   'diagnosis_id': self.ref('diagnosis', DIAGNOSIS), 'source': 'manual'})
        db.insert(self.con, 'treatment', {'case_id': case, 'drug': 'Секретный препарат', 'milk_hold_until': until,
                                          'source': 'manual'})

    def calve(self, animal, date):
        calving = db.insert(self.con, 'calving', {'dam_id': animal, 'date': date, 'lactation_no': 2, 'source': 'manual'})
        db.insert(self.con, 'calving_calf', {'calving_id': calving, 'seq': 1, 'sex': 'F', 'weight_kg': 35, 'alive': 1,
                                             'source': 'manual'})

    def dispose(self, animal, date, kind, reason):
        db.insert(self.con, 'disposal', {'animal_id': animal, 'date': date, 'type': kind, 'reason': reason,
                                         'act_no': f'T-{animal}', 'source': 'manual'})

    # ---------- чтение ----------

    def tab(self, who, name, **kwargs):
        return dashboard.tab(self.con, self.users[who], name, **kwargs)

    def everything(self, who):
        """Весь JSON, который роль может получить из раздела."""
        overview = dashboard.overview(self.con, self.users[who])
        tabs = [self.tab(who, t['id']) for t in overview['tabs']]
        return json.dumps([overview, tabs], ensure_ascii=False)

    @staticmethod
    def block(result, key):
        return next(s for s in result['sections'] if s['id'] == key)

    def keys(self, result):
        return [a['key'] for a in result['alerts']]


class RoleTest(Herd):
    TABS = {'manager': ['productivity', 'herd', 'health', 'economy'], 'zootech': ['productivity', 'herd'],
            'vet': ['health'], 'milking': ['milking'], 'maternity': ['maternity']}

    def test_each_profile_gets_its_tabs_and_nothing_else(self):
        for who, expected in self.TABS.items():
            overview = dashboard.overview(self.con, self.users[who])
            self.assertEqual([t['id'] for t in overview['tabs']], expected, who)
            for name in scope.TITLES:
                if name in expected:
                    self.assertEqual(self.tab(who, name)['id'], name)
                else:
                    with self.assertRaises(core.Forbidden, msg=(who, name)):
                        self.tab(who, name)

    def test_manager_sees_health_and_money(self):
        text = self.everything('manager')
        for part in (DIAGNOSIS, SECRET_REASON, '"economy"', '"money"'):
            self.assertIn(part, text)

    def test_zootech_sees_no_diagnoses_treatments_or_money(self):
        text = self.everything('zootech')
        for part in ('астит', 'Секретный', 'Ожидание по молоку', '₸', 'fin_', '"money"'):
            self.assertNotIn(part, text, part)
        reasons = [row[0] for row in self.block(self.tab('zootech', 'herd'), 'disposal-reasons')['rows']]
        self.assertEqual(sorted(reasons), [scope.HIDDEN_REASON, 'низкая продуктивность'])
        self.assertIn('scc-list', text)

    def test_vet_sees_health_without_money_or_milk_tables(self):
        text = self.everything('vet')
        for part in (DIAGNOSIS, SECRET_REASON):
            self.assertIn(part, text)
        for part in ('₸', '"money"', 'scc-list', 'avg-yield', 'Всего за контрольный день', 'Соматические клетки'):
            self.assertNotIn(part, text, part)
        reasons = [row[0] for row in self.block(self.tab('vet', 'health'), 'disposal-reasons')['rows']]
        self.assertEqual(reasons, [SECRET_REASON])  # зоотехническая выбраковка — не ветчасть

    def test_operators_see_only_their_section_without_secrets(self):
        for who in ('milking', 'maternity'):
            text = self.everything(who)
            for part in ('астит', 'Секретный', '₸', '"money"'):
                self.assertNotIn(part, text, (who, part))
        milking = self.tab('milking', 'milking')
        self.assertEqual(milking['groups'], ['Раздой', 'Дойное 1'])
        self.assertNotIn('disposal-list', json.dumps(milking))
        maternity = self.tab('maternity', 'maternity')
        self.assertNotIn('scc', json.dumps(maternity))
        self.assertEqual(self.block(maternity, 'disposal-list')['total'], 5)  # только выбывшие из «Сухостоя»
        for row in self.block(maternity, 'disposal-list')['rows']:
            self.assertIsInstance(row[1], str)  # карточки выбывших вне участка: номер без ссылки

    def test_group_filter_cannot_leave_the_zone(self):
        with self.assertRaises(core.Forbidden):
            self.tab('milking', 'milking', group='Сухостой')
        with self.assertRaises(core.Forbidden):
            self.tab('maternity', 'maternity', group='Раздой')
        with self.assertRaises(core.Invalid):
            self.tab('zootech', 'herd', group='Склад')
        with self.assertRaises(core.Invalid):
            self.tab('zootech', 'herd', months='7')
        self.assertEqual(self.tab('zootech', 'productivity', group='Сухостой')['group'], 'Сухостой')

    def test_operator_with_both_sections_and_with_none(self):
        both = self.operator('both', 'Раздой', 'Родильное')
        self.assertEqual(scope.tabs(both), ('milking', 'maternity'))
        self.assertEqual(scope.tabs(self.operator('none', 'Нетели')), ())

    def test_money_settings_are_private(self):
        config.change(self.con, self.boss, 'fin_milk_price', {'value': 987654, 'reason': 'тайная цена'})
        for user in (self.zoo, self.vet):
            self.assertNotIn('fin_', json.dumps(config.listing(self.con, user)))
            self.assertNotIn('987654', json.dumps(queries.audit(self.con, user, limit=500), ensure_ascii=False))
        self.assertIn('987654', json.dumps(queries.audit(self.con, self.boss, limit=500)))
        for user in (self.zoo, self.vet, self.milker):
            with self.assertRaises(core.Forbidden):
                config.change(self.con, user, 'fin_milk_price', {'value': 1, 'reason': 'r'})
        with self.assertRaises(core.Forbidden):
            config.change(self.con, self.boss, 'an_milk_drop_pct', {'value': 1, 'reason': 'r'})

    def test_reading_changes_nothing(self):
        before = self.count('audit_log'), self.count('dq_issue')
        for who in self.users:
            self.everything(who)
        self.assertEqual((self.count('audit_log'), self.count('dq_issue')), before)
        self.assertEqual(self.value('PRAGMA query_only'), 0)


class ChartTest(Herd):
    def test_yield_and_headcount_series(self):
        result = self.tab('zootech', 'productivity', group='Раздой')
        yields = self.block(result, 'avg-yield')
        self.assertEqual(yields['series'][0]['values'][-2:], [30.0, 25.0])
        self.assertEqual(self.block(result, 'scc-share')['series'][0]['values'][-1], 60.0)
        self.assertEqual(self.block(result, 'scc-list')['total'], 0)  # высокие СК только в одном замере
        herd = self.tab('zootech', 'herd', group='Сухостой')
        dry = self.block(herd, 'headcount')['series'][0]['values']
        self.assertEqual((dry[-2], dry[-1]), (12, 7))

    def test_disposal_breakdown_has_reason_date_group_and_animals(self):
        result = self.tab('manager', 'herd')
        reasons = self.block(result, 'disposal-reasons')
        death = next(r for r in reasons['rows'] if r[0] == SECRET_REASON)
        self.assertEqual(death[1:], ['гибель', 5, 'Сухостой — 5', '14.10.2026'])
        listed = self.block(result, 'disposal-list')
        self.assertEqual(listed['rows'][0][0], '14.10.2026')
        self.assertEqual(listed['rows'][0][2:], ['Сухостой', 'гибель', SECRET_REASON])
        self.assertIn('animal_id', listed['rows'][0][1])

    def test_maternity_counts(self):
        stats = {s['title']: s['value'] for s in self.tab('maternity', 'maternity')['stats']}
        self.assertEqual((stats['Сухостой'], stats['Выбыло с участка']), (7, 5))


class AlertTest(Herd):
    def test_milk_drop_and_somatic_share(self):
        result = self.tab('zootech', 'productivity', group='Раздой')
        drop = next(a for a in result['alerts'] if a['key'].startswith('milk-Раздой'))
        self.assertIn('30.0 → 25.0', drop['fact'])
        self.assertEqual((drop['group'], drop['total'], drop['level']), ('Раздой', 10, 'critical'))
        self.assertIn('scc-share', self.keys(result))

    def test_thresholds_are_adjustable_and_can_be_off(self):
        for key, value in (('an_milk_drop_pct', 0), ('an_scc_share_pct', 90), ('an_disposal_min', 0)):
            config.change(self.con, self.zoo, key, {'value': value, 'reason': 'проверка порога'})
        self.assertEqual(self.tab('zootech', 'productivity')['alerts'], [])
        self.assertEqual(self.tab('zootech', 'herd')['alerts'], [])
        config.change(self.con, self.zoo, 'an_milk_drop_litres', {'value': 4, 'reason': 'в литрах'})
        self.assertTrue(any(k.startswith('milk-') for k in self.keys(self.tab('zootech', 'productivity'))))

    def test_disposal_spike_hides_vet_reason_from_zootech(self):
        boss = next(a for a in self.tab('manager', 'herd')['alerts'] if SECRET_REASON in a['title'])
        self.assertEqual(boss['total'], 5)
        zoo = self.tab('zootech', 'herd')['alerts']
        self.assertTrue(any(scope.HIDDEN_REASON in a['title'] for a in zoo))
        self.assertTrue(any(a['title'] == 'Всплеск падежа' for a in zoo))
        self.assertTrue(any(a['title'] == 'Всплеск падежа' for a in self.tab('maternity', 'maternity')['alerts']))

    def test_money_alerts_only_for_manager(self):
        self.assertEqual(self.tab('manager', 'economy')['alerts'], [])  # без цены денежных оповещений нет
        for key, value in (('fin_milk_price', 200), ('fin_head_loss', 500000), ('fin_loss_limit', 1000000),
                           ('fin_income_min', 10 ** 9)):
            config.change(self.con, self.boss, key, {'value': value, 'reason': 'проверка'})
        self.assertEqual(self.keys(self.tab('manager', 'economy')), ['fin_loss_limit', 'fin_income_min'])
        self.assertIn('fin_loss_limit', [a['key'] for a in dashboard.overview(self.con, self.boss)['alerts']])
        for who in ('zootech', 'vet', 'milking', 'maternity'):
            self.assertNotIn('fin_', self.everything(who))


class EconomyTest(Herd):
    def stats(self, **given):
        return {s['title']: s['value'] for s in self.tab('manager', 'economy', given=given)['stats']}

    def test_without_price_no_money_and_with_price_it_adds_up(self):
        self.assertNotIn('Расчётная выручка, ₸', self.stats())
        stats = self.stats(price='100', cost='60', head='1000')
        litres = stats['Оценка надоя, л']
        self.assertGreater(litres, 0)
        self.assertAlmostEqual(stats['Расчётная выручка, ₸'], litres * 100, delta=1000)
        self.assertAlmostEqual(stats['Выручка минус себестоимость, ₸'], litres * 40, delta=100)
        self.assertEqual(self.value("SELECT count(*) FROM setting WHERE key LIKE 'fin_%'"), 0)  # расчёт не сохраняет цены

    def test_bad_price(self):
        for value in ('abc', '-1', 'nan'):
            with self.assertRaises(core.Invalid, msg=value):
                self.stats(price=value)


class FactorTest(Herd):
    def compare(self, who):
        return factors.compare(Data(self.con, self.users[who]), {'Раздой'}, FIRST, SECOND)

    def test_contributions_add_up_to_the_change(self):
        for who in self.users:
            result = self.compare(who)
            self.assertAlmostEqual(sum(i['litres'] for i in result['items']), result['change'], places=1, msg=who)
        self.assertEqual(self.compare('manager')['change'], -5.0)

    def test_health_factors_only_for_vet_and_manager(self):
        for who in ('manager', 'vet'):
            item = next(i for i in self.compare(who)['items'] if i['factor'].startswith(DIAGNOSIS))
            self.assertEqual((item['count'], item['litres']), (4, -2.0), who)
        for who in ('zootech', 'milking'):
            names = ' '.join(i['factor'] for i in self.compare(who)['items'])
            self.assertNotIn(DIAGNOSIS, names)
            self.assertNotIn('Ожидание', names)
            self.assertIn('Отелились между дойками', names)
            self.assertIn('Соматические клетки', names)

    def test_factors_are_facts_about_left_cows(self):
        with core.transaction(self.con):
            with db.acting(self.con, self.zoo.id, 'ui', reason='тест'):
                self.dispose(self.cows[19], '2026-09-10', 'выбраковка (продажа)', 'яловость')
                self.con.execute('UPDATE milk_test SET voided_at = ? WHERE animal_id IN (?, ?) AND test_date = ?',
                                 (SECOND, self.cows[19], self.cows[18], SECOND))
        names = {i['factor']: i['count'] for i in self.compare('zootech')['items']}
        self.assertEqual((names['Выбыли из стада'], names['Пропущена контрольная дойка']), (1, 1))

    def test_every_analysis_is_marked_as_a_hint(self):
        for who, tab in (('manager', 'productivity'), ('manager', 'herd'), ('vet', 'health'), ('milking', 'milking')):
            blocks = [s for s in self.tab(who, tab)['sections'] if s['kind'] == 'factors']
            self.assertTrue(blocks)
            self.assertTrue(all(b['disclaimer'] == 'Аналитическая подсказка — требует подтверждения специалиста.'
                                for b in blocks))

    def test_disposal_factors(self):
        block = self.block(self.tab('manager', 'herd'), 'disposal-factors')
        self.assertIn('6 гол.', block['blocks'][0]['title'])
        self.assertTrue(any(i['factor'] == f'Причина: {SECRET_REASON}' for i in block['blocks'][0]['items']))
        self.assertNotIn(SECRET_REASON, json.dumps(self.tab('zootech', 'herd'), ensure_ascii=False))


class EmptyTest(Base):
    def test_demo_book_does_not_break_any_tab(self):
        for user, tabs in ((self.boss, scope.ROLE_TABS['manager']), (self.vet, ('health',)), (self.oper, ('milking',))):
            dashboard.overview(self.con, user)
            for name in tabs:
                for months in ('3', '0'):
                    dashboard.tab(self.con, user, name, months=months)


class InterfaceTest(unittest.TestCase):
    def test_screen_is_wired(self):
        page = (WEB / 'index.html').read_text(encoding='utf-8')
        self.assertLess(page.index('src="charts.js"'), page.index('src="analytics.js"'))
        script = (WEB / 'analytics.js').read_text(encoding='utf-8')
        for part in ('alertCards', 'block.disclaimer', 'Открыть подробности', "can('settings.manager')"):
            self.assertIn(part, script)
        for name in ('charts.js', 'analytics.js'):
            self.assertNotIn('innerHTML', (WEB / name).read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
