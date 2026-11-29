"""Мастит: коровы с повторными случаями и молоко, которое не сдали из-за ожидания.

Пороги ниже — предположения команды, а не нормы, подтверждённые ветслужбой.
Что видно, зависит от роли: ветданные — тем, кому открыт раздел «Здоровье», удои и соматические
клетки — тем, кому открыты дойки.
"""
import datetime as dt
from collections import defaultdict

from .. import settings
from ..service import access

WINDOW_DAYS = 365
EPISODE_GAP = 14     # записи ближе этого срока друг к другу — один случай (например, две четверти)
CHRONIC_FROM = 2     # случаев за период, чтобы корова попала в список
SCC_HIGH = 200       # тыс./мл
SCC_LIMIT = 100      # строк в списке по соматическим клеткам
DRY_GROUP = 'Сухостой'
SOMATIC_TITLE = 'Соматические клетки: кого проверить'
HERD = "p.status = 'в стаде' AND p.record_state IN ('active','stub')"


def _date(text):
    return dt.date.fromisoformat(text)


def human(date):
    return '.'.join(reversed(date.split('-'))) if date else '—'


def period(con):
    """Последние 12 месяцев до сегодняшнего дня (или до даты из настройки «дата расчёта»)."""
    end = settings.load(con)['as_of_date'] or dt.date.today().isoformat()
    return (_date(end) - dt.timedelta(days=WINDOW_DAYS - 1)).isoformat(), end


def _cases(con):
    """{animal_id: [записи о мастите по дате: case_id, date, quarter, until]}"""
    out = defaultdict(list)
    for r in con.execute("""SELECT h.id, h.animal_id, h.date, h.udder_quarter, max(t.milk_hold_until) AS until
            FROM health_case h JOIN ref_item i ON i.id = h.diagnosis_id
            LEFT JOIN treatment t ON t.case_id = h.id AND t.voided_at IS NULL
            WHERE i.name = 'Мастит' AND h.voided_at IS NULL GROUP BY h.id ORDER BY h.date, h.id"""):
        out[r['animal_id']].append(dict(r))
    return out


def _episodes(items):
    """Даты начала отдельных случаев."""
    starts, previous = [], None
    for c in items:
        if previous is None or (_date(c['date']) - _date(previous)).days > EPISODE_GAP:
            starts.append(c['date'])
        previous = c['date']
    return starts


def summary(con):
    """[{animal_id, episodes, total, quarters, last, hold}] по всем коровам с маститом за период."""
    start, end = period(con)
    out = []
    for animal, items in _cases(con).items():
        starts = _episodes(items)
        recent = [d for d in starts if start <= d <= end]
        # дни ожидания внутри периода; пересекающиеся назначения не считаются дважды
        hold = set()
        for c in items:
            if c['until']:
                day, last = _date(max(c['date'], start)), _date(min(c['until'], end))
                while day <= last:
                    hold.add(day.isoformat())
                    day += dt.timedelta(days=1)
        if not recent and not hold:
            continue
        quarters = sorted({c['udder_quarter'] for c in items if c['udder_quarter'] and start <= c['date'] <= end})
        out.append({'animal_id': animal, 'episodes': len(recent), 'total': len(starts), 'quarters': quarters,
                    'last': starts[-1], 'hold': hold})
    return out


def _lost_days(con, animal, days):
    """Дни ожидания, когда корова могла доиться: после первого отёла, не в сухостое и до выбытия."""
    calvings = [r[0] for r in con.execute('SELECT date FROM calving WHERE dam_id = ? ORDER BY date', (animal,))]
    dried = [r[0] for r in con.execute("""SELECT m.date FROM movement m JOIN ref_item g ON g.id = m.to_group_id
        WHERE m.animal_id = ? AND g.name = ? AND m.voided_at IS NULL""", (animal, DRY_GROUP))]
    gone = con.execute('SELECT date FROM disposal WHERE animal_id = ? AND voided_at IS NULL', (animal,)).fetchone()

    def milking(day):
        last = max((c for c in calvings if c <= day), default=None)
        return (last is not None and not any(last < d <= day for d in dried)
                and (gone is None or day <= gone[0]))

    return sum(1 for day in days if milking(day))


def _yields(con, start, end):
    """({animal_id: средний удой по контрольным дойкам периода}, средний по всем замерам)."""
    cfg = settings.load(con)
    values = defaultdict(list)
    for r in con.execute("""SELECT animal_id, milk_kg FROM milk_test WHERE test_date BETWEEN ? AND ?
            AND voided_at IS NULL""", (start, end)):
        kg = settings.milk_value(r['milk_kg'], cfg)
        if kg is not None:
            values[r['animal_id']].append(kg)
    every = [v for items in values.values() for v in items]
    return ({a: sum(v) / len(v) for a, v in values.items()}, sum(every) / len(every) if every else None)


def _somatic(con):
    """{animal_id: [(дата, соматические клетки)] от последней дойки к ранним}"""
    out = defaultdict(list)
    for r in con.execute("""SELECT animal_id, test_date, scc FROM milk_test WHERE scc IS NOT NULL
            AND voided_at IS NULL ORDER BY test_date DESC, id DESC"""):
        out[r['animal_id']].append((r['test_date'], r['scc']))
    return out


def herd(con):
    return {r['animal_id']: r for r in con.execute(
        f'SELECT animal_id, inv, name, current_group FROM v_passport p WHERE {HERD}')}


def _link(a):
    text = ' '.join(x for x in (a['inv'] and f"№ {a['inv']}", a['name']) if x)
    return {'animal_id': a['animal_id'], 'text': text or f"id {a['animal_id']}"}


def chronic(con):
    """Коровы в стаде с повторными случаями за период (для задач ветврача)."""
    cows = herd(con)
    return sorted((s for s in summary(con) if s['animal_id'] in cows and s['episodes'] >= CHRONIC_FROM),
                  key=lambda s: (-s['episodes'], s['animal_id']))


def run(con, user):
    allowed = access.sections(user)
    health, milk = 'health' in allowed, 'milk' in allowed
    cows = herd(con)
    somatic = _somatic(con) if milk else {}
    if not health:
        return _somatic_report(con, cows, somatic)
    start, end = period(con)
    items = summary(con)
    repeated = [s for s in items if s['animal_id'] in cows and s['episodes'] >= CHRONIC_FROM]
    stats = [['Случаев мастита', sum(s['episodes'] for s in items)],
             ['Коров с маститом', sum(1 for s in items if s['episodes'])],
             [f'В стаде с повторами (от {CHRONIC_FROM})', len(repeated)],
             ['Коро-дней ожидания по молоку', sum(len(s['hold']) for s in items)]]
    filled = con.execute('SELECT max(date) FROM health_case WHERE voided_at IS NULL').fetchone()[0]
    notes = [f'Период: {human(start)} — {human(end)}. Ветжурнал заполнен по {human(filled)}.']
    how = [f'Записи с разницей до {EPISODE_GAP} дней считаются одним случаем. Порог «повторный мастит» — '
             'предположение команды, ветслужба его не подтверждала.']
    columns = ['Корова', 'Группа', 'Случаев за период', 'Всего случаев', 'Четверти', 'Последний случай', 'Дней ожидания']
    money = None
    lost = {}
    if milk:
        yields, average = _yields(con, start, end)
        for s in items:
            kg = yields.get(s['animal_id'], average)
            lost[s['animal_id']] = round(_lost_days(con, s['animal_id'], s['hold']) * kg) if kg else 0
        total = sum(lost.values())
        stats.append(['Оценка несданного молока, л', total])
        money = {'litres': total, 'label': 'Цена литра молока, ₸'}
        columns += ['Оценка потерь, л', 'Последние СК, тыс./мл']
        how.append('Оценка потерь = дни ожидания в период лактации × средний удой этой коровы по контрольным дойкам '
                     '(если замеров нет — средний по стаду; килограмм принят за литр). Фактически не сданное молоко в '
                     'учёте не измеряется. В сумму входят все коровы с маститом, включая одиночные случаи и выбывших.')
    repeated.sort(key=lambda s: (-lost.get(s['animal_id'], 0), -s['episodes'], -len(s['hold']), s['animal_id']))
    rows = []
    for s in repeated:
        a = cows[s['animal_id']]
        row = [_link(a), a['current_group'], s['episodes'], s['total'], ', '.join(s['quarters']) or '—',
               human(s['last']), len(s['hold'])]
        if milk:
            last = somatic.get(s['animal_id'])
            row += [lost[s['animal_id']], round(last[0][1]) if last else '—']
        rows.append(row)
    return {'stats': stats, 'money': money, 'columns': columns, 'rows': rows, 'notes': notes, 'how': how}


def _somatic_report(con, cows, somatic):
    """Для роли без ветданных: только то, что видно по контрольным дойкам."""
    found = [(a, tests) for a, tests in somatic.items()
             if a in cows and len(tests) >= 2 and tests[0][1] > SCC_HIGH and tests[1][1] > SCC_HIGH]
    found.sort(key=lambda x: (-x[1][0][1], x[0]))
    notes = ['Это повод проверить вымя, а не диагноз.']
    how = [f'В списке коровы, у которых соматические клетки в двух последних замерах выше {SCC_HIGH} тыс./мл.',
           'Диагнозы и лечения видят ветврач и руководитель. Здесь — только данные контрольных доек.']
    if len(found) > SCC_LIMIT:
        notes.append(f'Показаны {SCC_LIMIT} коров с самыми высокими значениями из {len(found)}.')
    return {'title': SOMATIC_TITLE, 'stats': [['Коров с высокими соматическими клетками', len(found)]],
            'notes': notes, 'how': how,
            'columns': ['Корова', 'Группа', 'Последний замер', 'СК, тыс./мл', 'Предыдущий замер', 'СК раньше'],
            'rows': [[_link(cows[a]), cows[a]['current_group'], human(t[0][0]), round(t[0][1]), human(t[1][0]),
                      round(t[1][1])] for a, t in found[:SCC_LIMIT]]}


MODULE = {
    'id': 'mastitis',
    'title': 'Мастит: проблемные коровы и потери молока',
    'description': 'Повторные случаи, дни без сдачи молока, соматические клетки и оценка потерь.',
    'run': run,
}
