"""Пороговые оповещения. Пороги задаются в настройках; 0 — оповещение выключено."""
from collections import Counter, defaultdict

from . import money, scope
from .data import SCC_HIGH, human, mean, shift

MIN_COWS = 10        # в группе с меньшим числом замеров среднее и доля слишком неустойчивы
NAMES = 8
SPIKE_DAYS = 30
BASE_WINDOWS = 6     # с каким числом предыдущих отрезков сравнивать выбытие


def _alert(key, title, fact, threshold, tab, section, group=None, level='warning', animals=()):
    animals = list(animals)
    return {'key': key, 'level': level, 'title': title, 'fact': fact, 'threshold': threshold, 'group': group,
            'tab': tab, 'section': section, 'animals': animals[:NAMES], 'total': len(animals)}


def _average(cows):
    values = [t['milk'] for t in cows.values() if t['milk'] is not None]
    return (mean(values), sum(values), len(values))


def milk_drop(data, tab, groups):
    """Падение среднего удоя в последней общей контрольной дойке: по всей выборке и по каждой группе."""
    percent, litres = data.cfg['an_milk_drop_pct'], data.cfg['an_milk_drop_litres']
    dates = list(data.tests)
    if len(dates) < 2 or not (percent or litres):
        return []
    first, second = dates[-2], dates[-1]
    allowed = groups or {t['group'] for t in data.tests[second].values() if t['group']}
    scopes = [(None, groups)] + [(g, {g}) for g in sorted(allowed)]
    out = []
    for name, chosen in scopes:
        before, after = data.session(first, chosen), data.session(second, chosen)
        old, old_total, n_old = _average(before)
        new, new_total, n_new = _average(after)
        if min(n_old, n_new) < MIN_COWS:
            continue
        lowered = sorted((after[a]['milk'] - before[a]['milk'], a) for a in before.keys() & after.keys()
                         if before[a]['milk'] is not None and after[a]['milk'] is not None
                         and after[a]['milk'] < before[a]['milk'])
        cows = [data.link(a) for _, a in lowered]
        limit = ' и '.join(x for x in (percent and f'{percent:g} %', litres and f'{litres:g} л') if x)
        label = f'группа «{name}»' if name else 'вся выборка'
        for what, was, now, unit, uses_litres in (('среднего удоя', old, new, 'л на корову', True),
                                                  ('суточного удоя', old_total, new_total, 'л всего', False)):
            drop = was - now
            share = 100 * drop / was if was else 0
            if (percent and share >= percent) or (uses_litres and litres and drop >= litres):
                out.append(_alert(
                    f'milk-{name or "all"}-{unit[2:]}', f'Падение {what}: {label}',
                    f'{human(first)} → {human(second)}: {was:.1f} → {now:.1f} {unit} (−{share:.1f} %), '
                    f'замеров {n_old} → {n_new}', f'порог падения {limit}', tab, 'factors', name,
                    'critical' if percent and share >= 2 * percent else 'warning', cows))
                break  # одно сообщение на группу: сначала средний удой, иначе суточный
    return out


def somatic(data, tab, groups):
    """Доля коров с соматическими клетками выше порога в последней дойке, где они измерялись."""
    limit = data.cfg['an_scc_share_pct']
    if not limit:
        return []
    for date in reversed(list(data.tests)):
        measured = {a: t for a, t in data.session(date, groups).items() if t['scc'] is not None}
        if len(measured) >= MIN_COWS:
            break
    else:
        return []
    by_group = defaultdict(list)
    for animal, t in measured.items():
        by_group[t['group'] or 'без группы'].append(t['scc'] > SCC_HIGH)
    high = sorted((a for a, t in measured.items() if t['scc'] > SCC_HIGH), key=lambda a: -measured[a]['scc'])
    share = 100 * len(high) / len(measured)
    worst = sorted(((100 * sum(v) / len(v), g) for g, v in by_group.items() if len(v) >= MIN_COWS), reverse=True)
    over = [(s, g) for s, g in worst if s > limit]
    if share <= limit and not over:
        return []
    names = ', '.join(f'{g} — {s:.0f} %' for s, g in over[:4])
    fact = f'{human(date)}: {len(high)} из {len(measured)} коров ({share:.0f} %) с СК выше {SCC_HIGH} тыс./мл'
    return [_alert('scc-share', 'Много коров с высокими соматическими клетками',
                   fact + (f'. Выше порога в группах: {names}' if names else ''), f'порог доли {limit:g} %', tab, 'scc-list',
                   over[0][1] if over else None, 'critical' if share >= 1.5 * limit else 'warning',
                   [data.link(a) for a in high])]


def disposal_items(data, tab):
    """Выбытия, которые роль видит на этой вкладке."""
    items = [{**d, 'animal_id': a} for a, d in data.disposals.items()]
    if data.user.role == 'operator':
        groups = set(scope.tab_groups(data.user, tab))
        return [d for d in items if d['group'] in groups]
    if data.user.role == 'vet':  # ветврачу — ветеринарная часть: падёж и выбытие по ветеринарным причинам
        return [d for d in items if d['type'] == 'гибель' or (d['reason'] and not scope.safe_reason(d['reason']))]
    return items


def disposal_spike(data, tab):
    count, ratio = data.cfg['an_disposal_min'], data.cfg['an_disposal_ratio']
    if not count:
        return []
    items = disposal_items(data, tab)
    cut, base = shift(data.end, -SPIKE_DAYS), shift(data.end, -SPIKE_DAYS * (BASE_WINDOWS + 1))
    out = []
    for kind, key in (('по причине', lambda d: scope.reason(data.user, d['reason'])),
                      ('вид', lambda d: 'падёж' if d['type'] == 'гибель' else None)):
        recent = Counter(key(d) for d in items if cut < d['date'] <= data.end)
        before = Counter(key(d) for d in items if base < d['date'] <= cut)
        for name, now in sorted(recent.items(), key=lambda x: (-x[1], str(x[0]))):
            usual = before[name] / BASE_WINDOWS
            if name is None or now < count or now < ratio * usual:
                continue
            found = [d for d in items if key(d) == name and cut < d['date'] <= data.end]
            groups = Counter(d['group'] or 'без группы' for d in found)
            out.append(_alert(
                f'disposal-{name}', f'Всплеск выбытия: {name}' if kind != 'вид' else 'Всплеск падежа',
                f'За {SPIKE_DAYS} дней до {human(data.end)} — {now} гол., в среднем за предыдущие {BASE_WINDOWS} таких '
                f'отрезков — {usual:.1f}', f'порог: от {count:g} гол. и в {ratio:g} раза выше обычного', tab, 'disposal-list',
                ', '.join(f'{g} ({n})' for g, n in groups.most_common(3)),
                'critical' if name == 'падёж' else 'warning', [data.link(d['animal_id']) for d in found]))
    return out


def positives(data):
    rows = data.con.execute("""SELECT DISTINCT q.animal_id FROM dq_issue q WHERE q.rule = 'VT-01'
        AND q.status = 'open'""").fetchall()
    cows = [data.link(r[0]) for r in rows if r[0] in data.herd_now]
    if not cows:
        return []
    return [_alert('positive', 'Положительные исследования без решения', f'{len(cows)} гол. в стаде с открытым флагом VT-01',
                   'порог: хотя бы одно', 'health', 'positive-list', level='critical', animals=cows)]


def finance(data):
    values = money.settings_values(data.cfg)
    last = money.last_days(data, values)
    out = []
    for key, field, title, above in (('fin_loss_limit', 'loss', 'Расчётные потери выше порога', True),
                                     ('fin_income_min', 'revenue', 'Расчётная выручка ниже порога', False)):
        limit = data.cfg[key]
        if not limit or not values['price']:
            continue
        value = last[field]
        if (value > limit) if above else (value < limit):
            out.append(_alert(key, title, f'За 30 дней до {human(data.end)}: {money.tenge(value)}',
                              f'порог {money.tenge(limit)}', 'economy', 'money', level='critical'))
    return out


def for_tab(data, tab, groups):
    """Оповещения вкладки — только то, что роль и так видит на этой вкладке."""
    role = data.user.role
    out = []
    if tab in ('productivity', 'milking'):
        out += milk_drop(data, tab, groups) + somatic(data, tab, groups)
    if tab in ('herd', 'maternity') or (tab == 'health' and role == 'vet'):
        out += disposal_spike(data, tab)
    if tab == 'health':
        out += positives(data)
    if tab == 'economy':
        out += finance(data)
    return out
