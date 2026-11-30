"""Данные из базы для расчётов аналитики: читаются один раз на запрос. Только чтение."""
import datetime as dt
from bisect import bisect_right
from collections import defaultdict
from functools import cached_property

from .. import flags, settings
from ..service import access
from .mastitis import HERD

HOSPITAL = 'Госпиталь'
DRY = 'Сухостой'
SCC_HIGH = 200          # тыс./мл
MONTHS = ('янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек')


def day(text):
    return dt.date.fromisoformat(text)


def shift(text, days):
    return (day(text) + dt.timedelta(days=days)).isoformat()


def human(text):
    return '.'.join(reversed(text.split('-'))) if text else '—'


def month_label(month):
    year, number = month.split('-')[:2]
    return f'{MONTHS[int(number) - 1]} {year[2:]}'


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def rounded(value, digits=1):
    return None if value is None else round(value, digits) + 0.0  # без «-0»


class Data:
    def __init__(self, con, user, months=12):
        self.con, self.user = con, user
        self.cfg = settings.load(con)
        self.end = self.cfg['as_of_date'] or self._last_record()
        if months:
            first = day(self.end).replace(day=1)
            year, month = divmod(first.year * 12 + first.month - 1 - (months - 1), 12)
            self.start = dt.date(year, month + 1, 1).isoformat()
        else:
            self.start = self._first_record()

    def _last_record(self):
        """Дата последней записи в журналах, но не позже сегодняшней."""
        today = dt.date.today().isoformat()
        found = [self.con.execute(f'SELECT max({column}) FROM {table} WHERE voided_at IS NULL AND {column} <= ?',
                                  (today,)).fetchone()[0]
                 for table, column in (('milk_test', 'test_date'), ('movement', 'date'), ('disposal', 'date'),
                                       ('calving', 'date'), ('health_case', 'date'))]
        return max((d for d in found if d), default=today)

    def _first_record(self):
        found = [self.con.execute(f'SELECT min({column}) FROM {table} WHERE voided_at IS NULL').fetchone()[0]
                 for table, column in (('milk_test', 'test_date'), ('movement', 'date'), ('disposal', 'date'))]
        return min((d for d in found if d), default=self.end)

    @property
    def months(self):
        out, current = [], day(self.start).replace(day=1)
        while current.isoformat() <= self.end:
            out.append(current.isoformat()[:7])
            current = (current + dt.timedelta(days=32)).replace(day=1)
        return out

    def month_ends(self):
        """Даты для графиков численности: конец каждого месяца, у последнего — дата данных."""
        out = []
        for month in self.months:
            following = (day(month + '-01') + dt.timedelta(days=32)).replace(day=1)
            out.append(min((following - dt.timedelta(days=1)).isoformat(), self.end))
        return out

    def within(self, date):
        return self.start <= date <= self.end

    # ---------- животные и группы ----------

    @cached_property
    def animals(self):
        return {r['id']: r for r in self.con.execute("""SELECT a.id, a.birth_date, a.arrival_date, a.name, a.record_state,
            (SELECT value FROM animal_identifier i WHERE i.animal_id = a.id AND i.kind = 'INV' ORDER BY i.id DESC LIMIT 1) AS inv
            FROM animal a WHERE a.voided_at IS NULL AND a.record_state IN ('active','stub')""")}

    @cached_property
    def herd_now(self):
        """{animal_id: текущая группа} для животных в стаде."""
        return {r['animal_id']: r['current_group'] for r in self.con.execute(
            f'SELECT animal_id, current_group FROM v_passport p WHERE {HERD}')}

    @cached_property
    def zone(self):
        """Животные, карточки которых пользователь может открыть (None — все)."""
        if self.user.role != 'operator':
            return None
        scope, args = access.scope(self.user)
        return {r[0] for r in self.con.execute(f'SELECT p.animal_id FROM v_passport p WHERE {scope}', args)}

    def link(self, animal):
        row = self.animals.get(animal)
        text = ' '.join(x for x in (row and row['inv'] and f"№ {row['inv']}", row and row['name']) if x) or f'id {animal}'
        if self.zone is not None and animal not in self.zone:
            return text  # вне участка: номер без ссылки на карточку
        return {'animal_id': animal, 'text': text}

    @cached_property
    def _moves(self):
        """{animal_id: ([даты обычных], [группы]), ([даты госпиталя], [в госпитале?])}"""
        plain, hospital = defaultdict(lambda: ([], [])), defaultdict(lambda: ([], []))
        for r in self.con.execute("""SELECT m.animal_id, m.date, m.kind, g.name FROM movement m
                LEFT JOIN ref_item g ON g.id = m.to_group_id WHERE m.voided_at IS NULL ORDER BY m.date, m.id"""):
            if r['kind'] in ('entry', 'transfer'):
                dates, values = plain[r['animal_id']]
                values.append(r['name'])
            else:
                dates, values = hospital[r['animal_id']]
                values.append(r['kind'] == 'hospital_in')
            dates.append(r['date'])
        return plain, hospital

    def group_at(self, animal, date):
        """Группа животного на дату — по тем же правилам, что и текущая группа в паспорте."""
        plain, hospital = self._moves
        if animal in hospital:
            dates, inside = hospital[animal]
            i = bisect_right(dates, date)
            if i and inside[i - 1]:
                return HOSPITAL
        if animal not in plain:
            return None
        dates, groups = plain[animal]
        i = bisect_right(dates, date)
        return groups[i - 1] if i else None

    @cached_property
    def moves(self):
        return [dict(r) for r in self.con.execute("""SELECT animal_id, date, kind FROM movement
            WHERE voided_at IS NULL ORDER BY date, id""")]

    # ---------- события ----------

    @cached_property
    def disposals(self):
        """{animal_id: выбытие}; группа — та, в которой животное было на дату выбытия."""
        out = {}
        for r in self.con.execute("""SELECT animal_id, date, type, reason FROM disposal
                WHERE voided_at IS NULL ORDER BY date, id"""):
            if r['animal_id'] in self.animals:
                out[r['animal_id']] = {**dict(r), 'group': self.group_at(r['animal_id'], r['date'])}
        return out

    def present(self, animal, date):
        """Было ли животное в стаде в этот день."""
        row = self.animals[animal]
        gone = self.disposals.get(animal)
        return (row['birth_date'] <= date and (row['arrival_date'] or '') <= date
                and (gone is None or gone['date'] > date))

    @cached_property
    def calvings(self):
        return [dict(r) for r in self.con.execute("""SELECT id, dam_id, date, ease, retained_placenta FROM calving
            WHERE voided_at IS NULL ORDER BY date, id""")]

    @cached_property
    def calves(self):
        return [dict(r) for r in self.con.execute("""SELECT f.calving_id, f.sex, f.weight_kg, f.alive, c.dam_id, c.date
            FROM calving_calf f JOIN calving c ON c.id = f.calving_id
            WHERE f.voided_at IS NULL AND c.voided_at IS NULL""")]

    @cached_property
    def calving_dates(self):
        out = defaultdict(list)
        for c in self.calvings:
            out[c['dam_id']].append(c['date'])
        return out

    def days_in_milk(self, animal, date):
        dates = self.calving_dates.get(animal, [])
        i = bisect_right(dates, date)
        return (day(date) - day(dates[i - 1])).days if i else None

    # ---------- контрольные дойки ----------

    @cached_property
    def tests(self):
        """{дата общей контрольной дойки: {animal_id: замер}} за всю историю."""
        _, sessions = flags.reference_dates(self.con, {**self.cfg, 'as_of_date': None})
        wanted = {d for d in sessions if d <= self.end}
        out = {d: {} for d in sorted(wanted)}
        for r in self.con.execute("""SELECT animal_id, test_date, milk_kg, fat_pct, protein_pct, scc FROM milk_test
                WHERE voided_at IS NULL ORDER BY test_date, id"""):
            if r['test_date'] in wanted:
                out[r['test_date']][r['animal_id']] = {
                    'milk': settings.milk_value(r['milk_kg'], self.cfg), 'fat': r['fat_pct'],
                    'protein': r['protein_pct'], 'scc': r['scc'], 'group': self.group_at(r['animal_id'], r['test_date'])}
        return out

    def session(self, date, groups=None):
        return {a: t for a, t in self.tests[date].items() if groups is None or t['group'] in groups}

    def sessions(self):
        return [d for d in self.tests if self.within(d)]

    @cached_property
    def somatic(self):
        """{animal_id: [(дата, СК)] от последнего замера к ранним} по всем замерам до даты данных."""
        out = defaultdict(list)
        for r in self.con.execute("""SELECT animal_id, test_date, scc FROM milk_test WHERE scc IS NOT NULL
                AND voided_at IS NULL AND test_date <= ? ORDER BY test_date DESC, id DESC""", (self.end,)):
            out[r['animal_id']].append((r['test_date'], r['scc']))
        return out

    def high_scc(self, groups=None):
        """Коровы в стаде с СК выше порога в двух последних замерах: [(animal_id, группа, замеры)]."""
        found = [(a, self.herd_now[a], t) for a, t in self.somatic.items()
                 if a in self.herd_now and (groups is None or self.herd_now[a] in groups)
                 and len(t) >= 2 and t[0][1] > SCC_HIGH and t[1][1] > SCC_HIGH]
        return sorted(found, key=lambda x: (-x[2][0][1], x[0]))

    # ---------- ветеринария (вызывать только для ролей с доступом) ----------

    @cached_property
    def cases(self):
        return [dict(r) for r in self.con.execute("""SELECT h.id, h.animal_id, h.date, i.name AS diagnosis,
              max(t.milk_hold_until) AS until
            FROM health_case h JOIN ref_item i ON i.id = h.diagnosis_id
            LEFT JOIN treatment t ON t.case_id = h.id AND t.voided_at IS NULL
            WHERE h.voided_at IS NULL GROUP BY h.id ORDER BY h.date, h.id""")]

    @cached_property
    def positives(self):
        return [dict(r) for r in self.con.execute("""SELECT animal_id, date, type FROM vet_procedure
            WHERE result = 'POS' AND voided_at IS NULL ORDER BY date, id""")]

    @cached_property
    def dried(self):
        out = defaultdict(list)
        plain, _ = self._moves
        for animal, (dates, groups) in plain.items():
            out[animal] = [d for d, g in zip(dates, groups) if g == DRY]
        return out

    def milking(self, animal, date):
        """Могла ли корова доиться: после отёла, не в сухостое и до выбытия."""
        dates = self.calving_dates.get(animal, [])
        i = bisect_right(dates, date)
        if not i:
            return False
        gone = self.disposals.get(animal)
        return (not any(dates[i - 1] < d <= date for d in self.dried.get(animal, []))
                and (gone is None or date <= gone['date']))

    @cached_property
    def hold_days(self):
        """{animal_id: {даты ожидания по молоку внутри периода}}; пересечения считаются один раз."""
        out = defaultdict(set)
        for c in self.cases:
            if not c['until'] or c['animal_id'] not in self.animals:
                continue
            current, last = day(max(c['date'], self.start)), day(min(c['until'], self.end))
            while current <= last:
                out[c['animal_id']].add(current.isoformat())
                current += dt.timedelta(days=1)
        return out

    @cached_property
    def hold_losses(self):
        """{месяц: литры} — дни ожидания в лактацию × средний удой коровы (или стада) за период."""
        yields = defaultdict(list)
        for date in self.sessions():
            for animal, t in self.tests[date].items():
                if t['milk'] is not None:
                    yields[animal].append(t['milk'])
        average = mean([v for values in yields.values() for v in values])
        out = defaultdict(float)
        for animal, days in self.hold_days.items():
            kg = mean(yields.get(animal, [])) or average
            for date in days:
                if kg and self.milking(animal, date):
                    out[date[:7]] += kg
        return out
