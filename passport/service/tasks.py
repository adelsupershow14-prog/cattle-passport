"""«Задачи на сегодня»: что проверить и сделать, по роли и участку. Только чтение.

Сроки считаются от сегодняшней даты (или от настройки «дата расчёта»). Журналы могут отставать,
поэтому вместе с задачами отдаются даты их актуальности.
"""
import datetime as dt

from .. import flags, settings
from ..analytics import mastitis
from . import access, fast

LIMIT = 100               # строк в одном списке
PREGNANCY_FROM = 30       # дней после осеменения, раньше УЗИ не проводят (предположение команды)
GESTATION = 280           # расчётная стельность, дней (предположение команды)
CALVING_HORIZON = 21      # за сколько дней предупреждать об отёле


def _date(text):
    return dt.date.fromisoformat(text)


human = mastitis.human


def _marks(values):
    return access.marks(list(values))


def _cows(con, user):
    """Животные в стаде, видимые пользователю."""
    scope, args = access.scope(user)
    return {r['animal_id']: r for r in con.execute(
        f"""SELECT p.animal_id, p.inv, p.name, p.current_group FROM v_passport p
            WHERE {mastitis.HERD} AND {scope}""", args)}


def _milk_hold(con, user, cows, today):
    detailed = 'health' in access.sections(user)
    found = {}
    # открытые флаги VT-03 (действующее или не подтверждённое закрытым ожидание) и сроки не раньше сегодняшнего дня
    for r in con.execute("""SELECT h.animal_id, h.raw_text, t.milk_hold_until AS until FROM treatment t
            JOIN health_case h ON h.id = t.case_id
            WHERE t.voided_at IS NULL AND h.voided_at IS NULL AND t.milk_hold_until IS NOT NULL AND h.date <= ?
              AND (t.milk_hold_until >= ? OR t.id IN (SELECT ref FROM dq_issue WHERE rule = 'VT-03' AND status = 'open'))
            """, (today, today)):
        if r['animal_id'] in cows and r['until'] > found.get(r['animal_id'], ('',))[0]:
            found[r['animal_id']] = (r['until'], r['raw_text'])
    out = []
    for animal, (until, diagnosis) in found.items():
        active = until >= today
        text = (f'Не сдавать по {human(until)} включительно' if active
                else f'По журналу ожидание было до {human(until)}: проверьте перед сдачей')
        out.append({'animal_id': animal, 'detail': text + (f' · {diagnosis}' if detailed else ''),
                    'state': 'critical' if active else 'gap', 'order': (not active, until)})
    return out


def _positive(con, user, cows):
    items = [dict(r) for r in con.execute(
        "SELECT animal_id, rule, message FROM dq_issue WHERE rule = 'VT-01' AND status = 'open'")]
    access.redact_issues(user, items)
    return [{'animal_id': i['animal_id'], 'detail': i['message'], 'state': 'critical', 'order': (i['message'],)}
            for i in items if i['animal_id'] in cows]


def _last_inseminations(con, today):
    """Последнее осеменение каждой коровы, после которого не было отёла, с результатами УЗИ."""
    last = {}
    for r in con.execute('SELECT id, animal_id, date FROM insemination WHERE voided_at IS NULL AND date <= ? ORDER BY date, id',
                         (today,)):
        last[r['animal_id']] = r
    calved = dict(con.execute('SELECT dam_id, max(date) FROM calving GROUP BY dam_id'))
    results = {}
    for r in con.execute('SELECT insemination_id, result FROM pregnancy_check WHERE voided_at IS NULL ORDER BY date, id'):
        results[r['insemination_id']] = r['result']  # действует последнее УЗИ
    return {a: (i['date'], results.get(i['id'])) for a, i in last.items()
            if calved.get(a) is None or calved[a] < i['date']}


def _pregnancy_check(cfg, cows, inseminations, today):
    out = []
    for animal, (date, result) in inseminations.items():
        passed = (_date(today) - _date(date)).days
        if animal not in cows or result is not None or not PREGNANCY_FROM <= passed <= cfg['gestation_overdue_days']:
            continue
        late = passed > cfg['uzi_overdue_days']
        out.append({'animal_id': animal, 'state': 'gap' if late else 'info', 'order': (not late, -passed),
                    'detail': f'Осеменение {human(date)}, прошло {passed} дн.' + (' — срок УЗИ прошёл' if late else '')})
    return out


def _calving(con, cfg, cows, inseminations, today):
    aborted = dict(con.execute("""SELECT h.animal_id, max(h.date) FROM health_case h JOIN ref_item r ON r.id = h.diagnosis_id
        WHERE r.name = 'Прерывание стельности' AND h.voided_at IS NULL GROUP BY h.animal_id"""))
    out = []
    for animal, (date, result) in inseminations.items():
        passed = (_date(today) - _date(date)).days
        expected = (_date(date) + dt.timedelta(days=GESTATION)).isoformat()
        left = (_date(expected) - _date(today)).days
        if (animal not in cows or result != 'PREGNANT' or left > CALVING_HORIZON
                or passed > cfg['gestation_overdue_days'] or aborted.get(animal, '') > date):
            continue
        when = f'через {left} дн.' if left > 0 else 'сегодня' if left == 0 else f'срок прошёл {-left} дн. назад'
        out.append({'animal_id': animal, 'state': 'gap' if left <= 0 else 'info', 'order': (expected,),
                    'detail': f'Ожидаемый отёл {human(expected)} ({when})'})
    return out


def _open_treatments(con, cfg, cows, today):
    """Те же незакрытые случаи, что в «Быстром внесении»."""
    limit = (_date(today) - dt.timedelta(days=cfg['active_case_days'])).isoformat()
    found = {}
    for r in con.execute("""SELECT h.animal_id, h.date, h.raw_text, h.source, max(t.milk_hold_until) AS hold,
              max(date(h.date, '+' || max(coalesce(t.course_days, 1) - 1, 0) || ' days')) AS course_end
            FROM health_case h JOIN treatment t ON t.case_id = h.id
            WHERE h.recovered_on IS NULL AND h.voided_at IS NULL AND t.voided_at IS NULL
            GROUP BY h.id ORDER BY h.date, h.id"""):
        if r['animal_id'] in cows and (r['source'] == 'manual'
                                       or max(r['course_end'] or r['date'], r['hold'] or '') >= limit):
            found.setdefault(r['animal_id'], []).append(r)
    out = []
    for animal, cases in found.items():
        done = max(c['course_end'] or c['date'] for c in cases) < today
        text = '; '.join(f"{c['raw_text']} с {human(c['date'])}" for c in cases)
        out.append({'animal_id': animal, 'state': 'gap' if done else 'info', 'order': (not done, cases[0]['date']),
                    'detail': text + (' — курс окончен, отметьте исход' if done else '')})
    return out


def _chronic(con, cows):
    return [{'animal_id': s['animal_id'], 'state': 'info', 'order': (-s['episodes'], s['last']),
             'detail': f"Случаев за 12 мес: {s['episodes']}, последний {human(s['last'])}"
                       + (f", четверти: {', '.join(s['quarters'])}" if s['quarters'] else '')}
            for s in mastitis.chronic(con) if s['animal_id'] in cows]


def today(con, user):
    cfg = settings.load(con)
    day = cfg['as_of_date'] or dt.date.today().isoformat()
    sections = access.sections(user)
    cows = _cows(con, user)
    scenarios = {key for key, _ in fast.SCENARIOS.get(user.role, [])}
    blocks = []

    def add(key, title, items, scenario=None, label=None, note=None):
        action = {'scenario': scenario, 'label': label} if scenario in scenarios else None
        items.sort(key=lambda i: (i.pop('order'), cows[i['animal_id']]['inv'] or ''))
        for i in items[:LIMIT]:
            a = cows[i['animal_id']]
            i.update(inv=a['inv'], name=a['name'], group=a['current_group'])
        blocks.append({'key': key, 'title': title, 'total': len(items), 'items': items[:LIMIT],
                       'action': action, 'note': note})

    add('hold', 'Ожидание по молоку', _milk_hold(con, user, cows, day),
        note='Красные — не сдавать сейчас; жёлтые — срок по журналу прошёл, проверьте перед сдачей.')
    add('positive', 'Положительные исследования', _positive(con, user, cows), 'vet_procedure', 'Исследование')
    if 'health' in sections:
        add('treatment', 'Незакрытые лечения', _open_treatments(con, cfg, cows, day), 'recovery', 'Выздоровление',
            f"Записи из файла показаны, пока с конца курса или ожидания прошло не больше {cfg['active_case_days']} дн.")
    if 'repro' in sections:
        inseminations = _last_inseminations(con, day)
        add('pregnancy', 'Ждут УЗИ', _pregnancy_check(cfg, cows, inseminations, day), 'pregnancy_check', 'Результат УЗИ',
            f"С {PREGNANCY_FROM}-го дня после осеменения; после {cfg['uzi_overdue_days']} дн. срок считается пропущенным.")
        if 'calving' in sections:
            add('calving', 'Скоро отёл', _calving(con, cfg, cows, inseminations, day), 'calving', 'Отёл',
                f'Расчёт: осеменение + {GESTATION} дн., на {CALVING_HORIZON} дн. вперёд. Давно просроченные — в '
                'паспорте животного с флагом RP-02.')
    if 'health' in sections:
        add('mastitis', 'Повторный мастит', _chronic(con, cows), 'health', 'Заболевание')

    as_of, _ = flags.reference_dates(con, cfg)
    journals = [('repro', 'осеменения', 'insemination'), ('calving', 'отёлы', 'calving'), ('milk', 'дойки', 'milk_test'),
                ('health', 'ветжурнал', 'health_case')]
    return {'today': day, 'blocks': blocks,
            'data_dates': [{'title': title, 'date': as_of.get(table)} for section, title, table in journals
                           if section in sections]}
