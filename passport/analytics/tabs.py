"""Содержимое вкладок аналитики. Каждая функция возвращает только то, что открыто роли."""
import datetime as dt
from collections import Counter, defaultdict

from ..service import tasks
from . import alerts, factors, mastitis, money, scope
from .blocks import chart, stat, table
from .data import SCC_HIGH, human, mean, month_label, rounded, shift

PERIODS = (3, 6, 12, 24, 0)      # месяцев; 0 — всё время
CATEGORIES = (('Дойные', ('Раздой', 'Дойное 1', 'Дойное 2', 'Новотельные')), ('Сухостой', ('Сухостой',)),
              ('Родильное', ('Родильное',)),
              ('Нетели и тёлки', ('Нетели', 'Телки 3-6 мес', 'Телки 6-12 мес', 'Телки случного возраста')),
              ('Телята', ('Телята до 3 мес', 'Профилакторий')), ('Прочие', ('Госпиталь', 'Карантин', None)))
CATEGORY = {group: name for name, groups in CATEGORIES for group in groups}


def _dates(data):
    return [human(d)[:5] + '.' + d[2:4] for d in data.sessions()]


def _count(data, items, date=lambda x: x['date']):
    """Количество по месяцам периода."""
    found = Counter(date(x)[:7] for x in items if data.within(date(x)))
    return [found[m] for m in data.months]


# ---------- дойка ----------

def _yield_blocks(data, groups):
    sessions = [data.session(d, groups) for d in data.sessions()]
    values = lambda s, field: [t[field] for t in s.values() if t[field] is not None]
    avg = [rounded(mean(values(s, 'milk'))) for s in sessions]
    total = [round(sum(values(s, 'milk'))) if s else None for s in sessions]
    share = [rounded(100 * sum(v > SCC_HIGH for v in c) / len(c)) if (c := values(s, 'scc')) else None for s in sessions]
    labels = _dates(data)
    return [
        chart('avg-yield', 'Средний удой на корову в контрольный день', labels, [('Удой', avg)], 'л',
              note='Один замер — одна общая контрольная дойка; килограмм принят за литр.'),
        chart('total-yield', 'Суточный удой всех коров с замером', labels, [('Удой', total)], 'л',
              note='Зависит и от удоя, и от числа коров с замером.'),
        chart('milked', 'Коров с замером', labels, [('Коров', [len(values(s, 'milk')) for s in sessions])], 'гол.'),
        chart('quality', 'Жир и белок', labels,
              [('Жир', [rounded(mean(values(s, 'fat')), 2) for s in sessions]),
               ('Белок', [rounded(mean(values(s, 'protein')), 2) for s in sessions])], '%',
              note='Пропуск на линии — в этот день показатель не измеряли.'),
        chart('scc-share', f'Доля коров с соматическими клетками выше {SCC_HIGH} тыс./мл', labels,
              [('Доля', share)], '%'),
    ]


def _group_comparison(data, groups):
    dates = data.sessions()
    if not dates:
        return table('groups', 'Сравнение групп', ['Группа'], [])
    last, previous = dates[-1], dates[-2] if len(dates) > 1 else None
    quality = next((d for d in reversed(dates) if any(t['scc'] is not None for t in data.tests[d].values())), last)
    names = sorted({t['group'] or 'без группы' for t in data.session(last, groups).values()})
    rows = []
    for name in names:
        chosen = {None if name == 'без группы' else name}
        now, lab = data.session(last, chosen), data.session(quality, chosen)
        before = data.session(previous, chosen) if previous else {}
        value = mean([t['milk'] for t in now.values()])
        old = mean([t['milk'] for t in before.values()])
        counted = [t['scc'] for t in lab.values() if t['scc'] is not None]
        rows.append([name, len(now), rounded(value), None if old is None or value is None else rounded(value - old),
                     rounded(mean([t['fat'] for t in lab.values()]), 2),
                     rounded(mean([t['protein'] for t in lab.values()]), 2),
                     rounded(100 * sum(c > SCC_HIGH for c in counted) / len(counted)) if counted else None])
    return table('groups', 'Сравнение групп',
                 ['Группа', 'Коров', 'Удой, л', 'Изменение, л', 'Жир, %', 'Белок, %', f'СК выше {SCC_HIGH}, %'], rows,
                 f'Удой — {human(last)}, изменение — к предыдущей дойке; жир, белок и СК — {human(quality)}. '
                 'Группа — та, в которой корова была в день замера.')


def _scc_list(data, groups):
    rows = [[data.link(a), group, human(t[0][0]), round(t[0][1]), human(t[1][0]), round(t[1][1])]
            for a, group, t in data.high_scc(groups)]
    return table('scc-list', f'Соматические клетки выше {SCC_HIGH} в двух последних замерах',
                 ['Корова', 'Группа сейчас', 'Последний замер', 'СК, тыс./мл', 'Предыдущий', 'СК раньше'], rows,
                 'Это повод проверить вымя, а не диагноз.', 'Таких коров нет')


def _yield_stats(data, groups):
    dates = data.sessions()
    if not dates:
        return []
    now = [t['milk'] for t in data.session(dates[-1], groups).values() if t['milk'] is not None]
    before = [t['milk'] for t in data.session(dates[-2], groups).values() if t['milk'] is not None] if len(dates) > 1 else []
    value = mean(now)
    hint = f'к предыдущей: {value - mean(before):+.1f} л' if now and before else None
    return [stat('Средний удой, л', rounded(value), hint),
            stat('Суточный удой, л', round(sum(now)), f'дойка {human(dates[-1])}'),
            stat('Коров с замером', len(now)),
            stat(f'СК выше {SCC_HIGH} дважды', len(data.high_scc(groups)), 'в стаде сейчас')]


def productivity(data, groups):
    return {'stats': _yield_stats(data, groups),
            'sections': [*_yield_blocks(data, groups), _group_comparison(data, groups), _scc_list(data, groups),
                         factors.yields(data, groups)]}


# ---------- поголовье ----------

def _headcount(data, groups, by_group=False):
    """Численность на конец каждого месяца: по категориям или по группам участка."""
    dates = data.month_ends()
    names = sorted(groups) if by_group else [name for name, _ in CATEGORIES]
    counts = {name: [0] * len(dates) for name in names}
    for animal in data.animals:
        for i, date in enumerate(dates):
            if not data.present(animal, date):
                continue
            group = data.group_at(animal, date)
            if groups is not None and group not in groups:
                continue
            counts[group if by_group else CATEGORY.get(group, 'Прочие')][i] += 1
    out = chart('headcount', 'Поголовье на конец месяца', [month_label(m) for m in data.months],
                [(n, counts[n]) for n in names], 'гол.', 'stack', 'Текущий месяц — на дату данных ' + human(data.end) + '.')
    out['series'] = [s for s in out['series'] if any(s['values'])]
    return out


def _group_table(data, groups):
    now = Counter(g or 'без группы' for g in data.herd_now.values() if groups is None or g in groups)
    cut = shift(data.end, -30)
    then = Counter(data.group_at(a, cut) or 'без группы' for a in data.animals
                   if data.present(a, cut) and (groups is None or data.group_at(a, cut) in groups))
    rows = [[name, now[name], now[name] - then[name]] for name in sorted(now.keys() | then.keys(), key=lambda k: -now[k])]
    return table('group-count', 'Группы сейчас', ['Группа', 'Голов', 'Изменение за 30 дней'], rows)


def _disposal_blocks(data, items, groups):
    items = [d for d in items if data.within(d['date']) and (groups is None or d['group'] in groups)]
    items.sort(key=lambda d: (d['date'], d['animal_id']), reverse=True)
    types = [t for t, _ in Counter(d['type'] for d in items).most_common()]
    monthly = chart('disposal-months', 'Выбытие и падёж по месяцам', [month_label(m) for m in data.months],
                    [(t, _count(data, [d for d in items if d['type'] == t])) for t in types[:5]]
                    + ([('другое', _count(data, [d for d in items if d['type'] in types[5:]]))] if types[5:] else []),
                    'гол.', 'stack')
    found = defaultdict(list)
    for d in items:
        found[scope.reason(data.user, d['reason']), d['type']].append(d)
    summary = []
    for (why, kind), heads in sorted(found.items(), key=lambda x: (-len(x[1]), x[0])):
        where = Counter(d['group'] or 'без группы' for d in heads)
        summary.append([why, kind, len(heads), ', '.join(f'{g} — {n}' for g, n in where.most_common(4)),
                        human(heads[0]['date'])])
    note = None if scope.health(data.user) else \
        'Ветеринарные причины выбытия в аналитике вашей роли скрыты.'
    return [monthly,
            table('disposal-reasons', 'Причины выбытия и падежа', ['Причина', 'Вид', 'Голов', 'Группы', 'Последний случай'],
                  summary, note),
            table('disposal-list', 'Выбывшие животные', ['Дата', 'Животное', 'Группа', 'Вид', 'Причина'],
                  [[human(d['date']), data.link(d['animal_id']), d['group'], d['type'],
                    scope.reason(data.user, d['reason'])] for d in items])], items


def _balance(data, groups):
    inside = lambda animal, date: groups is None or data.group_at(animal, date) in groups
    calvings = [c for c in data.calvings if c['dam_id'] in data.animals and inside(c['dam_id'], c['date'])]
    ids = {c['id'] for c in calvings}
    born = [c for c in data.calves if c['calving_id'] in ids and c['alive']]
    arrivals = [{'date': a['arrival_date']} for i, a in data.animals.items()
                if a['arrival_date'] and inside(i, a['arrival_date'])]
    gone = [d for a, d in data.disposals.items() if groups is None or d['group'] in groups]
    transfers = [m for m in data.moves if m['kind'] != 'entry' and inside(m['animal_id'], m['date'])]
    labels = [month_label(m) for m in data.months]
    return [chart('balance', 'Поступление и выбытие', labels,
                  [('Живые телята', _count(data, born)), ('Поступило', _count(data, arrivals)),
                   ('Выбыло', _count(data, gone))], 'гол.', 'bars'),
            chart('calvings', 'Отёлы', labels, [('Отёлы', _count(data, calvings))], 'отёлов', 'bars'),
            chart('transfers', 'Переводы между группами', labels, [('Переводы', _count(data, transfers))], 'записей', 'bars',
                  'Включая переводы в госпиталь и обратно.')]


def herd(data, groups):
    blocks, items = _disposal_blocks(data, alerts.disposal_items(data, 'herd'), groups)
    now = [g for g in data.herd_now.values() if groups is None or g in groups]
    kinds = Counter(d['type'] for d in items)
    stats = [stat('Поголовье сейчас', len(now)),
             stat('В дойных группах', sum(CATEGORY.get(g) == 'Дойные' for g in now)),
             stat('Выбыло за период', len(items)), stat('Из них падёж', kinds['гибель'])]
    return {'stats': stats,
            'sections': [_headcount(data, groups), _group_table(data, groups), *_balance(data, groups), *blocks,
                         factors.disposals(data, [d for d in alerts.disposal_items(data, 'herd')
                                                  if groups is None or d['group'] in groups])]}


# ---------- здоровье (только роли с ветданными) ----------

def health(data, groups):
    """Вызывается только для ролей с разделом «Здоровье» (см. scope.ROLE_TABS)."""
    inside = lambda animal, date: animal in data.animals and (groups is None or data.group_at(animal, date) in groups)
    cases = [c for c in data.cases if data.within(c['date']) and inside(c['animal_id'], c['date'])]
    positives = [p for p in data.positives if data.within(p['date']) and inside(p['animal_id'], p['date'])]
    repeated = [s for s in mastitis.summary(data.con) if s['animal_id'] in data.herd_now
                and s['episodes'] >= mastitis.CHRONIC_FROM
                and (groups is None or data.herd_now[s['animal_id']] in groups)]
    repeated.sort(key=lambda s: (-s['episodes'], -len(s['hold']), s['animal_id']))
    hold = Counter(d[:7] for a, days in data.hold_days.items() if groups is None or data.herd_now.get(a) in groups
                   for d in days)
    labels = [month_label(m) for m in data.months]
    mast = [c for c in cases if c['diagnosis'] == 'Мастит']
    diagnoses = Counter(c['diagnosis'] for c in cases).most_common(10)
    flagged = tasks._positive(data.con, data.user, {a: None for a in data.herd_now
                                                   if groups is None or data.herd_now[a] in groups})
    holding = tasks._milk_hold(data.con, data.user, {a: None for a in data.herd_now
                                                    if groups is None or data.herd_now[a] in groups},
                               data.cfg['as_of_date'] or _today())
    impact = factors.case_impact(data)
    impact_rows = sorted(([name, len(found), rounded(mean([f[3] for f in found])), rounded(mean([f[4] for f in found])),
                           rounded(mean([f[0] for f in found]))] for name, found in impact.items()), key=lambda r: r[4])
    worst = sorted((f + (name,) for name, found in impact.items() for f in found), key=lambda f: (f[0], f[1]))[:20]
    items = [d for d in alerts.disposal_items(data, 'herd')
             if d['type'] == 'гибель' or (d['reason'] and not scope.safe_reason(d['reason']))]
    disposal_blocks, shown = _disposal_blocks(data, items, groups)
    stats = [stat('Случаев заболеваний', len(cases), 'записи ветжурнала за период'),
             stat('Записей о мастите', len(mast), f'коров: {len({c["animal_id"] for c in mast})}'),
             stat('С повторным маститом', len(repeated), 'в стаде, за 12 месяцев'),
             stat('Коро-дней ожидания', sum(hold.values()), 'за период'),
             stat('Положительных исследований', len(positives), 'за период'),
             stat('Падёж и вет. выбытие', len(shown), 'за период')]
    sections = [
        chart('cases', 'Записи о заболеваниях по месяцам', labels,
              [('Мастит', _count(data, mast)),
               ('Другие', _count(data, [c for c in cases if c['diagnosis'] != 'Мастит']))], 'записей', 'stack'),
        chart('diagnoses', 'Частые диагнозы за период', [d for d, _ in diagnoses],
              [('Записей', [n for _, n in diagnoses])], 'записей', 'rank'),
        chart('hold', 'Дни ожидания по молоку', labels, [('Коро-дни', [hold[m] for m in data.months])], 'дней', 'bars'),
        chart('positives', 'Положительные исследования по месяцам', labels, [('Результаты', _count(data, positives))],
              'записей', 'bars'),
        table('repeated', 'Повторный мастит: коровы в стаде',
              ['Корова', 'Группа', 'Случаев за 12 месяцев', 'Всего случаев', 'Четверти', 'Последний случай'],
              [[data.link(s['animal_id']), data.herd_now[s['animal_id']], s['episodes'], s['total'],
                ', '.join(s['quarters']) or '—', human(s['last'])] for s in repeated],
              f'Записи с разницей до {mastitis.EPISODE_GAP} дней — один случай.', 'Повторных случаев нет'),
        table('hold-list', 'Ожидание по молоку: проверить сейчас', ['Животное', 'Группа', 'Что известно'],
              [[data.link(i['animal_id']), data.herd_now[i['animal_id']], i['detail']] for i in holding],
              empty='Действующих ограничений нет'),
        table('positive-list', 'Открытые положительные исследования', ['Животное', 'Группа', 'Что известно'],
              [[data.link(i['animal_id']), data.herd_now[i['animal_id']], i['detail']] for i in flagged],
              empty='Открытых положительных результатов нет'),
        table('impact', 'Удой до и после заболевания',
              ['Диагноз', 'Случаев с замерами', 'До, л', 'После, л', 'Изменение, л'], impact_rows,
              'Ближайшие контрольные дойки не дальше 45 дней до и после записи. Сезон и стадия лактации не учтены: '
              'это наблюдение, а не доказанное влияние.', 'Нет случаев с замерами до и после'),
        table('impact-cows', 'Самое большое снижение удоя после записи',
              ['Корова', 'Дата записи', 'Диагноз', 'До, л', 'После, л'],
              [[data.link(f[1]), human(f[2]), f[5], rounded(f[3]), rounded(f[4])] for f in worst if f[0] < 0]),
        factors.yields(data, groups),
        *disposal_blocks,
        factors.disposals(data, [d for d in items if groups is None or d['group'] in groups]),
    ]
    return {'stats': stats, 'sections': sections}


def _today():
    return dt.date.today().isoformat()


# ---------- участки операторов ----------

def _restrictions(data, groups):
    """Действующие ограничения без диагнозов (для оператора формулировки уже обезличены)."""
    cows = {a: None for a, g in data.herd_now.items() if g in groups}
    found = tasks._milk_hold(data.con, data.user, cows, data.cfg['as_of_date'] or _today()) \
        + tasks._positive(data.con, data.user, cows)
    found.sort(key=lambda i: (i['state'] != 'critical', i['animal_id']))
    return table('hold-list', 'Животные с ограничениями', ['Животное', 'Группа', 'Что сделать или проверить'],
                 [[data.link(i['animal_id']), data.herd_now[i['animal_id']], i['detail']] for i in found],
                 empty='Ограничений нет')


def _restricted_animals(data, groups):
    """Сколько животных участка имеют хотя бы одно ограничение (в списке у коровы может быть две строки)."""
    cows = {a: None for a, g in data.herd_now.items() if g in groups}
    found = tasks._milk_hold(data.con, data.user, cows, data.cfg['as_of_date'] or _today()) \
        + tasks._positive(data.con, data.user, cows)
    return len({item['animal_id'] for item in found})


def milking(data, groups):
    now = sum(g in groups for g in data.herd_now.values())
    restrictions = _restrictions(data, groups)
    return {'stats': [stat('Коров в ваших группах', now), *_yield_stats(data, groups),
                      stat('С ограничениями', _restricted_animals(data, groups))],
            'sections': [restrictions, _scc_list(data, groups), *_yield_blocks(data, groups),
                         _group_comparison(data, groups), _headcount(data, groups, by_group=True),
                         factors.yields(data, groups)]}


def maternity(data, groups):
    def here(c):
        """Отёл участка: корова была в его группе в день отёла или накануне."""
        return any(data.group_at(c['dam_id'], d) in groups for d in (c['date'], shift(c['date'], -1)))

    calvings = [c for c in data.calvings if data.within(c['date']) and c['dam_id'] in data.animals and here(c)]
    ids = {c['id'] for c in calvings}
    calves = [c for c in data.calves if c['calving_id'] in ids]
    alive = [c for c in calves if c['alive']]
    labels = [month_label(m) for m in data.months]
    items = alerts.disposal_items(data, 'maternity')
    disposal_blocks, gone = _disposal_blocks(data, items, groups)
    now = Counter(g for g in data.herd_now.values() if g in groups)
    cows = {a: None for a, g in data.herd_now.items() if g in groups}
    today = data.cfg['as_of_date'] or _today()
    expected = tasks._calving(data.con, data.cfg, cows, tasks._last_inseminations(data.con, today), today)
    expected.sort(key=lambda i: i['order'])
    restrictions = _restrictions(data, groups)
    stats = [stat(g, now[g], 'сейчас') for g in sorted(groups)]
    stats += [stat('Отёлов за период', len(calvings)),
              stat('Телят: живых / мёртвых', f'{len(alive)} / {len(calves) - len(alive)}'),
              stat('Выбыло с участка', len(gone), f'падёж: {sum(d["type"] == "гибель" for d in gone)}')]
    weights = lambda sex: rounded(mean([c['weight_kg'] for c in alive if c['sex'] == sex]))
    sections = [
        restrictions,
        table('expected', 'Ожидаемые отёлы', ['Животное', 'Группа', 'Срок'],
              [[data.link(i['animal_id']), data.herd_now[i['animal_id']], i['detail']] for i in expected],
              empty='Ближайших отёлов по учёту нет'),
        _headcount(data, groups, by_group=True),
        chart('calvings', 'Отёлы по месяцам', labels, [('Отёлы', _count(data, calvings))], 'отёлов', 'bars'),
        chart('calves', 'Приплод по месяцам', labels,
              [('Живые', _count(data, alive)), ('Мёртвые', _count(data, [c for c in calves if not c['alive']]))],
              'телят', 'stack'),
        table('calf-summary', 'Приплод за период', ['Пол', 'Живых', 'Средний вес, кг'],
              [[title, sum(c['sex'] == sex for c in alive), weights(sex)] for sex, title in (('F', 'тёлочки'), ('M', 'бычки'))]),
        table('calving-notes', 'Отёлы с осложнениями',
              ['Дата', 'Корова', 'Ход отёла', 'Задержание последа'],
              [[human(c['date']), data.link(c['dam_id']), c['ease'], 'да' if c['retained_placenta'] else 'нет']
               for c in reversed(calvings)
               if c['retained_placenta'] or (c['ease'] and c['ease'].strip().lower() not in EASY)],
              empty='Осложнений в записях отёлов нет'),
        *disposal_blocks,
        factors.disposals(data, [d for d in items if d['group'] in groups]),
    ]
    return {'stats': stats, 'sections': sections}


EASY = ('легкий', 'лёгкий', 'нормальный', 'без помощи', 'самостоятельный', 'легко', 'норма', '1')


# ---------- деньги (только руководитель) ----------

def economy(data, groups, given=None):
    values = money.settings_values(data.cfg, given)
    found = money.monthly(data)
    labels = [month_label(m) for m in data.months]
    row = lambda field: [round(found[m][field]) if m in found else 0 for m in data.months]
    litres, held, heads = row('litres'), row('hold_litres'), row('lost_heads')
    total, lost_milk, lost_heads = sum(litres), sum(held), sum(heads)
    price, cost, head = values['price'], values['cost'], values['head']
    stats = [stat('Оценка надоя, л', total, 'за период'), stat('Недополучено из-за ожидания, л', lost_milk),
             stat('Падёж и вынужденная выбраковка, гол.', lost_heads)]
    sections = [{'kind': 'money', 'id': 'money', 'title': 'Цены для расчёта', 'values': values,
                 'saved': {n: data.cfg[k] for n, k in money.FIELDS.items()}},
                chart('litres', 'Оценка надоя по месяцам', labels, [('Молоко', litres)], 'л', 'bars',
                      'Суточный удой контрольной дойки × дни с предыдущей дойки. Месяц без контрольной дойки пуст.')]
    if price:
        revenue = [round(v * price) for v in litres]
        losses_milk = [round(v * price) for v in held]
        losses_heads = [v * head for v in heads]
        stats += [stat('Расчётная выручка, ₸', sum(revenue)),
                  stat('Потери, ₸', sum(losses_milk) + sum(losses_heads), 'молоко и поголовье')]
        if cost:
            stats.append(stat('Выручка минус себестоимость, ₸', round(total * (price - cost))))
        sections.append(chart('revenue', 'Расчётная выручка по месяцам', labels,
                              [('Выручка', revenue)] + ([('Себестоимость', [round(v * cost) for v in litres])] if cost else []),
                              '₸', 'bars'))
        sections.append(chart('losses', 'Расчётные потери по месяцам', labels,
                              [('Молоко', losses_milk), ('Поголовье', [round(v) for v in losses_heads])], '₸', 'stack',
                              None if head else 'Оценка потери одного животного не задана: поголовье в тенге не считается.'))
    sections.append(table('economy-months', 'По месяцам', ['Месяц', 'Надой, л', 'Выручка, ₸', 'Потери молока, л',
                                                          'Выбыло с потерей, гол.', 'Потери, ₸'],
                          [[label, v, round(v * price) if price else None, h, n,
                            round(h * price + n * head) if price else None]
                           for label, v, h, n in zip(labels, litres, held, heads)], limit=200))
    notes = ['Это ориентир, а не бухгалтерский учёт: сданное и оплаченное молоко в базе не фиксируется.',
             'Потери молока — дни ожидания в лактацию × средний удой коровы по контрольным дойкам периода.']
    if not price:
        notes.insert(0, 'Введите цену литра — без неё суммы в тенге не рассчитываются.')
    return {'stats': stats, 'sections': sections, 'notes': notes}


BUILDERS = {'productivity': productivity, 'herd': herd, 'health': health, 'milking': milking,
            'maternity': maternity, 'economy': economy}
