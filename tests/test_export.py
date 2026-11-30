"""Выгрузка аналитики в CSV и печатный отчёт: права ролей, участок, фильтры, кодировка."""
import csv
import io
import json
import unittest
from pathlib import Path

from passport.analytics import export, scope
from passport.service import config, core
from tests.test_analytics import DIAGNOSIS, SECRET_REASON, Herd

WEB = Path(__file__).resolve().parent.parent / 'passport' / 'web'
read = lambda name: (WEB / name).read_text(encoding='utf-8')
PROFILES = ('manager', 'zootech', 'vet', 'milking', 'maternity')


class Export(Herd):
    def report(self, who, tab, **kwargs):
        return export.build(self.con, self.users[who], tab, **kwargs)

    def csv_text(self, who, tab, **kwargs):
        return export.to_csv(self.report(who, tab, full=True, **kwargs)).decode('utf-8-sig')

    def everything(self, who):
        """Все отчёты роли в обоих форматах одной строкой."""
        return ''.join(json.dumps(self.report(who, t), ensure_ascii=False) + self.csv_text(who, t)
                       for t in scope.tabs(self.users[who]))


class AccessTest(Export):
    def test_only_own_tabs_can_be_exported(self):
        for who in PROFILES:
            for tab in scope.TITLES:
                if tab in scope.tabs(self.users[who]):
                    self.assertEqual(self.report(who, tab)['tab'], tab)
                else:
                    with self.assertRaises(core.Forbidden, msg=(who, tab)):
                        self.report(who, tab)

    def test_foreign_group_is_refused(self):
        for who, tab, group in (('milking', 'milking', 'Сухостой'), ('maternity', 'maternity', 'Раздой')):
            with self.assertRaises(core.Forbidden):
                self.report(who, tab, group=group)

    def test_closed_data_never_gets_into_a_file(self):
        for key, value in (('fin_milk_price', 987654), ('fin_loss_limit', 1), ('fin_head_loss', 555)):
            config.change(self.con, self.boss, key, {'value': value, 'reason': 'проверка'})
        closed = {'zootech': ['астит', 'Секретный', 'Ожидание по молоку', '₸', '987654', 'fin_'],
                  'vet': ['₸', '987654', 'fin_', 'Соматические клетки', 'Всего за контрольный день'],
                  'milking': ['астит', 'Секретный', '₸', '987654', 'fin_', SECRET_REASON],
                  'maternity': ['астит', 'Секретный', '₸', '987654', 'fin_', SECRET_REASON]}
        for who, parts in closed.items():
            text = self.everything(who)
            for part in parts:
                self.assertNotIn(part, text, (who, part))
        boss = self.everything('manager')
        for part in ('987654', '₸', DIAGNOSIS, SECRET_REASON):
            self.assertIn(part, boss)

    def test_money_given_in_the_request_is_ignored_for_others(self):
        text = self.csv_text('zootech', 'herd', given={'price': '987654'})
        self.assertNotIn('987654', text)

    def test_operator_report_stays_inside_the_section(self):
        report = self.report('maternity', 'maternity')
        self.assertIn(['Фильтр по группам', 'участок: Сухостой, Родильное'], report['meta'])
        gone = next(s for s in report['sections'] if s['title'] == 'Выбывшие животные')
        self.assertEqual({row[2] for row in gone['rows']}, {'Сухостой'})
        milking = self.csv_text('milking', 'milking')
        self.assertNotIn('Сухостой;', milking)
        self.assertNotIn('5100', milking)  # номера коров другого участка

    def test_export_reads_only(self):
        before = self.count('audit_log'), self.count('dq_issue')
        for who in PROFILES:
            self.everything(who)
        self.assertEqual((self.count('audit_log'), self.count('dq_issue')), before)
        self.assertEqual(self.value('PRAGMA query_only'), 0)


class ContentTest(Export):
    def test_header_filters_thresholds_and_hint(self):
        report = self.report('zootech', 'productivity', months='3', group='Раздой')
        meta = dict(report['meta'])
        self.assertEqual((meta['Роль'], meta['Фильтр по группам']), ('Зоотехник', 'группа «Раздой»'))
        self.assertTrue(meta['Период'].startswith('3 месяца: 01.08.2026 — 20.10.2026'))
        self.assertIn('Производительность', meta['Раздел'])
        self.assertRegex(meta['Сформирован'], r'^\d\d\.\d\d\.\d{4} \d\d:\d\d$')
        self.assertEqual(report['farm'][:14], 'ТОО «Якорь-СК»')
        self.assertEqual([row[1] for row in report['thresholds']], [5, 'выключено', 25])
        self.assertEqual(report['parameters'], [])
        self.assertTrue(any('Падение среднего удоя' in a['title'] for a in report['alerts']))
        factors = next(s for s in report['sections'] if s['kind'] == 'factors')
        self.assertEqual(factors['disclaimer'], 'Аналитическая подсказка — требует подтверждения специалиста.')
        self.assertIn('требует подтверждения специалиста', self.csv_text('zootech', 'productivity'))

    def test_export_matches_the_screen(self):
        screen = self.tab('manager', 'herd', group='Сухостой')
        report = self.report('manager', 'herd', group='Сухостой')
        self.assertEqual([s[:2] for s in report['stats']], [[s['title'], s['value']] for s in screen['stats']])
        self.assertEqual(len(report['alerts']), len(screen['alerts']))

    def test_economy_shows_the_prices_used(self):
        config.change(self.con, self.boss, 'fin_milk_cost', {'value': 90, 'reason': 'проверка'})
        report = self.report('manager', 'economy', given={'price': '150'})
        self.assertEqual(report['parameters'][:2], [
            ['Цена литра молока, ₸', 150.0, 'введена только для этого расчёта'],
            ['Себестоимость литра молока, ₸', 90, 'из настроек']])
        self.assertIn('Расчётная выручка, ₸', [s[0] for s in report['stats']])
        text = self.csv_text('manager', 'economy', given={'price': '150'})
        self.assertIn('Цена литра молока, ₸;150;введена только для этого расчёта', text)

    def test_health_report_includes_the_mastitis_table_for_manager_only(self):
        titles = lambda who: [s['title'] for s in self.report(who, 'health')['sections']]
        self.assertTrue(any(t.startswith('Мастит: проблемные коровы') for t in titles('manager')))
        self.assertFalse(any(t.startswith('Мастит: проблемные коровы') for t in titles('vet')))

    def test_csv_has_all_rows_and_screen_report_says_when_it_does_not(self):
        with self.writing():
            for i in range(120):
                self.dispose(self.animal(1000 + i, 'Раздой'), '2026-10-18', 'продажа', 'реализация')
        listed = lambda r: next(s for s in r['sections'] if s['title'] == 'Выбывшие животные')
        short, full = listed(self.report('zootech', 'herd')), listed(self.report('zootech', 'herd', full=True))
        self.assertEqual((len(short['rows']), short['total'], len(full['rows'])), (100, 126, 126))
        self.assertEqual(len(next(s for s in self.tab('zootech', 'herd')['sections'] if s['id'] == 'disposal-list')['rows']), 100)

    def writing(self):
        from passport import db
        from contextlib import contextmanager

        @contextmanager
        def scope_():
            with core.transaction(self.con):
                with db.acting(self.con, self.zoo.id, 'ui', reason='тест'):
                    yield
        return scope_()


class CsvTest(Export):
    def test_bom_delimiter_and_cyrillic(self):
        data = export.to_csv(self.report('manager', 'productivity', full=True))
        self.assertTrue(data.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(data.count(b'\xef\xbb\xbf'), 1)
        rows = list(csv.reader(io.StringIO(data.decode('utf-8-sig'), newline=''), delimiter=';'))
        self.assertEqual(rows[0], ['Цифровой паспорт КРС'])
        self.assertIn(['Роль', 'Руководитель'], rows)
        self.assertIn('Ключевые показатели', [r[0] for r in rows if r])
        self.assertIn('3,7', [cell for r in rows for cell in r])  # десятичная запятая

    def test_quotes_newlines_separators_and_formulas(self):
        report = self.report('zootech', 'herd')
        nasty = ['Корова "Зорька"; первая', 'две\nстроки', '=HYPERLINK("x")', '+1', '-2', '@cmd', -3.5, 4.0, None]
        report['sections'] = [{'kind': 'table', 'title': 'Проверка', 'columns': ['a'] * len(nasty), 'rows': [nasty],
                               'note': None, 'total': 1, 'empty': ''}]
        text = export.to_csv(report).decode('utf-8-sig')
        rows = list(csv.reader(io.StringIO(text, newline=''), delimiter=';'))
        found = next(r for r in rows if r and r[0].startswith('Корова'))
        self.assertEqual(found, ['Корова "Зорька"; первая', 'две\nстроки', '\'=HYPERLINK("x")', "'+1", "'-2", "'@cmd",
                                 '-3,5', '4', ''])
        self.assertIn('"Корова ""Зорька""; первая"', text)

    def test_no_cell_can_start_a_formula(self):
        for who in PROFILES:
            for tab in scope.tabs(self.users[who]):
                for row in csv.reader(io.StringIO(self.csv_text(who, tab), newline=''), delimiter=';'):
                    for cell in row:
                        self.assertFalse(cell[:1] in ('=', '+', '@'), (who, tab, cell))


class InterfaceTest(unittest.TestCase):
    def test_buttons_report_and_print(self):
        script, app, css = read('analytics.js'), read('app.js'), read('style.css')
        for part in ('Скачать CSV', 'Отчёт / PDF', 'window.print()', 'exportButtons(current.id, params)',
                     '/export.csv?', '/report?'):
            self.assertIn(part, script)
        self.assertIn("report: ['analytics'", app)
        printed = css[css.index('/* ---------- аналитика: выгрузка'):css.index('/* ---------- аналитика ----------')]
        for part in ('@media print', '.fab, .sky { display: none !important; }', 'break-inside: avoid',
                     'table-header-group'):
            self.assertIn(part, printed)


if __name__ == '__main__':
    unittest.main()
