"""Анализатор факторов: что в учёте происходило одновременно с изменением показателя.

Это расчёт по правилам, а не нейросеть. Изменение среднего удоя между двумя контрольными дойками
раскладывается по коровам: сумма вкладов всех строк точно равна самому изменению. Каждая корова
отнесена ровно к одному признаку — первому подходящему по порядку. Совпадение по времени не
доказывает причину.
"""
from collections import Counter, defaultdict

from . import scope
from .data import DRY, HOSPITAL, SCC_HIGH, day, human, mean, rounded, shift

DISCLAIMER = 'Аналитическая подсказка — требует подтверждения специалиста.'
SHOWN = 3           # сколько изменений разбирать
ANIMALS = 8         # сколько номеров показывать в строке
MIN_COWS = 5        # на меньшем числе замеров выводы не строятся
OTHER = 'Прочие изменения'


def _disposed(data, animal, after, until):
    gone = data.disposals.get(animal)
    return gone is not None and after < gone['date'] <= until


def _health_between(data, after, until):
    """(коровы с записью о болезни, коровы с ожиданием по молоку) между датами."""
    sick, held = defaultdict(set), set()
    for c in data.cases:
        if shift(after, -14) < c['date'] <= until:
            sick[c['animal_id']].add(c['diagnosis'])
        if c['until'] and c['date'] <= until and c['until'] > after:
            held.add(c['animal_id'])
    return sick, held


class _Classifier:
    def __init__(self, data, groups, first, second):
        self.data, self.groups, self.first, self.second = data, groups, first, second
        self.health = scope.health(data.user)
        self.sick, self.held = _health_between(data, first, second) if self.health else ({}, set())
        self.calved = {c['dam_id'] for c in data.calvings if first < c['date'] <= second}

    def illness(self, animal):
        if 'Мастит' in self.sick.get(animal, ()):
            return 'Мастит (записи ветжурнала)'
        if animal in self.sick:
            return 'Другие заболевания и лечения'
        if animal in self.held:
            return 'Ожидание по молоку после лечения'
        return None

    def left(self, animal):
        """Корова была в прошлой дойке и нет в этой."""
        data, group = self.data, self.data.group_at(animal, self.second)
        if _disposed(data, animal, self.first, self.second):
            return 'Выбыли из стада'
        if self.health and self.illness(animal):
            return f'Нет замера: {self.illness(animal).lower()}'
        if group == DRY:
            return 'Запущены в сухостой'
        if group == HOSPITAL:
            return 'Переведены в госпиталь'
        if self.groups is not None and group not in self.groups:
            return 'Переведены в другие группы'
        return 'Пропущена контрольная дойка'

    def joined(self, animal):
        if animal in self.calved:
            return 'Новые после отёла'
        if self.groups is not None and self.data.group_at(animal, self.first) not in self.groups:
            return 'Переведены из других групп'
        return 'Замер появился (в прошлый раз его не было)'

    def stayed(self, animal, before, after):
        if self.health and self.illness(animal):
            return self.illness(animal)
        if animal in self.calved:
            return 'Отелились между дойками'
        if before['group'] != after['group']:
            return 'Сменили группу'
        if before['scc'] is not None and after['scc'] is not None and before['scc'] <= SCC_HIGH < after['scc']:
            return f'Соматические клетки поднялись выше {SCC_HIGH} тыс./мл'
        dim = self.data.days_in_milk(animal, self.second)
        if dim is None:
            return 'Те же коровы, отёл не указан'
        if dim <= 100:
            return 'Те же коровы, начало лактации (до 100 дней)'
        return 'Те же коровы, середина лактации (101–200 дней)' if dim <= 200 else \
            'Те же коровы, поздняя лактация (дольше 200 дней)'


def compare(data, groups, first, second):
    """Разложение изменения среднего удоя между двумя контрольными дойками (None — мало замеров)."""
    a = {k: v for k, v in data.session(first, groups).items() if v['milk'] is not None}
    b = {k: v for k, v in data.session(second, groups).items() if v['milk'] is not None}
    if len(a) < MIN_COWS or len(b) < MIN_COWS:
        return None
    old, new = mean([v['milk'] for v in a.values()]), mean([v['milk'] for v in b.values()])
    kinds = _Classifier(data, groups, first, second)
    found = defaultdict(lambda: {'litres': 0.0, 'cows': [], 'changes': []})

    def add(name, animal, litres, change=None):
        entry = found[name]
        entry['litres'] += litres / len(b)
        entry['cows'].append((litres, animal))
        if change is not None:
            entry['changes'].append(change)

    for animal in a.keys() | b.keys():
        before, after = a.get(animal), b.get(animal)
        if before and after:
            change = after['milk'] - before['milk']
            add(kinds.stayed(animal, before, after), animal, change, change)
        elif after:
            add(kinds.joined(animal), animal, after['milk'] - old)
        else:
            add(kinds.left(animal), animal, -(before['milk'] - old))
    # ветврачу открыт только раздел здоровья: остальные признаки сворачиваются в одну строку
    if data.user.role == 'vet':
        rest = {'litres': 0.0, 'cows': [], 'changes': []}
        for name in [n for n in found if not any(w in n.lower() for w in ('мастит', 'заболев', 'ожидание', 'госпиталь'))]:
            rest['litres'] += found.pop(name)['litres']
        if rest['litres']:
            found[OTHER] = rest
    falling = new < old
    items = []
    for name, entry in sorted(found.items(), key=lambda x: (x[1]['litres'] if falling else -x[1]['litres'], x[0])):
        count = len(entry['cows'])
        text = f'{count} гол.' if count else 'вне раздела ветврача'
        if entry['changes']:
            text += f", удой этих коров в среднем {mean(entry['changes']):+.1f} кг"
        # первыми — коровы, сильнее всего толкавшие показатель в сторону изменения
        cows = [data.link(c) for _, c in sorted(entry['cows'], reverse=not falling)[:ANIMALS]]
        items.append({'factor': name, 'litres': round(entry['litres'], 2) + 0.0, 'count': count, 'text': text, 'animals': cows})
    total_a, total_b = sum(v['milk'] for v in a.values()), sum(v['milk'] for v in b.values())
    percent = 100 * (new - old) / old if old else 0
    facts = [f'Замеров: {len(a)} → {len(b)}. Всего за контрольный день: {total_a:,.0f} → {total_b:,.0f} л.'.replace(',', ' ')]
    high = lambda s: sum(1 for v in s.values() if v['scc'] is not None and v['scc'] > SCC_HIGH)
    measured = lambda s: sum(1 for v in s.values() if v['scc'] is not None)
    if measured(a) and measured(b):
        facts.append(f'Коров с СК выше {SCC_HIGH}: {high(a)} из {measured(a)} → {high(b)} из {measured(b)}.')
    if data.user.role == 'vet':  # суммарные надои и соматические клетки — раздел дойки, ветврачу он закрыт
        facts = []
    return {'from': first, 'to': second, 'before': rounded(old), 'after': rounded(new), 'percent': rounded(percent),
            'change': round(new - old, 2), 'items': items, 'facts': facts,
            'title': f"{'Падение' if falling else 'Рост'} среднего удоя {human(first)} → {human(second)}: "
                     f'{old:.1f} → {new:.1f} кг ({percent:+.1f} %)'}


def yields(data, groups):
    """Последнее изменение и самые заметные за период."""
    dates = data.sessions()
    pairs = [c for c in (compare(data, groups, a, b) for a, b in zip(dates, dates[1:])) if c]
    if not pairs:
        return {'kind': 'factors', 'id': 'factors', 'title': 'Анализатор факторов: удой', 'blocks': [],
                'empty': 'Для сравнения нужны две общие контрольные дойки за период.', 'disclaimer': DISCLAIMER}
    biggest = sorted(pairs[:-1], key=lambda p: -abs(p['percent']))[:SHOWN - 1]
    return {'kind': 'factors', 'id': 'factors', 'title': 'Анализатор факторов: удой',
            'note': 'Сумма вкладов в строках равна изменению среднего удоя. Каждая корова учтена в одной строке. '
                    'Расчёт по правилам на записях базы, без нейросети.',
            'blocks': [pairs[-1], *biggest], 'disclaimer': DISCLAIMER}


def disposals(data, items, window=90):
    """Чем последние дни выбытия отличаются от предыдущих такой же длины. items — уже отфильтрованные выбытия."""
    cut, earlier = shift(data.end, -window), shift(data.end, -2 * window)
    recent = [d for d in items if cut < d['date'] <= data.end]
    before = [d for d in items if earlier < d['date'] <= cut]
    block = {'kind': 'factors', 'id': 'disposal-factors', 'title': 'Анализатор факторов: выбытие', 'disclaimer': DISCLAIMER}
    if not recent and not before:
        return {**block, 'blocks': [], 'empty': 'За последние полгода выбытий нет.'}
    rows = []
    for label, key in (('Причина', lambda d: scope.reason(data.user, d['reason'])), ('Вид', lambda d: d['type']),
                       ('Группа', lambda d: d['group'] or 'без группы')):
        now, then = Counter(map(key, recent)), Counter(map(key, before))
        changed = sorted(now.keys() | then.keys(), key=lambda k: (-abs(now[k] - then[k]), k))
        for name in changed[:3]:
            if now[name] != then[name]:
                rows.append({'factor': f'{label}: {name}', 'litres': None, 'count': now[name],
                             'text': f'{then[name]} → {now[name]} гол.',
                             'animals': [data.link(d['animal_id']) for d in recent if key(d) == name][:ANIMALS]})
    facts = []
    if recent:
        fresh = sum(1 for d in recent
                    if (dim := data.days_in_milk(d['animal_id'], d['date'])) is not None and dim <= 60)
        facts.append(f'Выбыли в первые 60 дней после отёла: {fresh} из {len(recent)}.')
        if scope.health(data.user):
            sick = {d['animal_id'] for d in recent for c in data.cases
                    if c['animal_id'] == d['animal_id'] and shift(d['date'], -90) <= c['date'] <= d['date']}
            facts.append(f'Имели записи о болезни за 90 дней до выбытия: {len(sick)} из {len(recent)}.')
    title = (f'Выбытие за {window} дней до {human(data.end)}: {len(recent)} гол., '
             f'за предыдущие {window} дней: {len(before)}')
    return {**block, 'blocks': [{'title': title, 'items': rows, 'facts': facts}],
            'note': 'Показаны самые большие изменения по причинам, видам и группам.'}


def case_impact(data, before_days=45, after_days=45):
    """Удой до и после заболевания: только коровы, у которых есть замеры по обе стороны."""
    history = defaultdict(list)
    for date, cows in data.tests.items():
        for animal, t in cows.items():
            if t['milk'] is not None:
                history[animal].append((date, t['milk']))
    out = defaultdict(list)
    for c in data.cases:
        if not data.within(c['date']):
            continue
        earlier = [(d, v) for d, v in history.get(c['animal_id'], ()) if 0 < (day(c['date']) - day(d)).days <= before_days]
        later = [(d, v) for d, v in history.get(c['animal_id'], ()) if 0 <= (day(d) - day(c['date'])).days <= after_days]
        if earlier and later:
            out[c['diagnosis']].append((later[0][1] - earlier[-1][1], c['animal_id'], c['date'], earlier[-1][1], later[0][1]))
    return out
