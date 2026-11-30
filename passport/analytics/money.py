"""Ориентировочные деньги по контрольным дойкам. Только для руководителя.

Фактически сданное и оплаченное молоко в учёте нет: объём оценивается как суточный удой контрольной
дойки, умноженный на число дней, прошедших с предыдущей дойки.
"""
import datetime as dt
from collections import defaultdict

from ..service.core import Invalid
from .data import day, mean, shift

FIELDS = {'price': 'fin_milk_price', 'cost': 'fin_milk_cost', 'head': 'fin_head_loss'}
MAX_DAYS = 45        # одна контрольная дойка не представляет больше этого срока
FIRST_DAYS = 30
LOST_TYPES = ('гибель', 'вынужденная выбраковка')


def settings_values(cfg, given=None):
    """Цены из настроек; присланные в запросе заменяют их только в этом расчёте."""
    out = {}
    for name, key in FIELDS.items():
        raw = (given or {}).get(name)
        if raw in (None, ''):
            out[name] = cfg[key]
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise Invalid('Цена и оценка потерь должны быть числами')
        if not 0 <= value <= 1e9:
            raise Invalid('Цена и оценка потерь должны быть от 0 до 1 000 000 000')
        out[name] = value
    return out


def tenge(value):
    return f'{round(value):,} ₸'.replace(',', ' ')


def volumes(data):
    """[(дата дойки, литры за представляемые дни, дней)] по всей истории."""
    out, previous = [], None
    for date, cows in data.tests.items():
        days = FIRST_DAYS if previous is None else min((day(date) - day(previous)).days, MAX_DAYS)
        total = sum(t['milk'] for t in cows.values() if t['milk'] is not None)
        out.append((date, total * days, days))
        previous = date
    return out


def monthly(data):
    """{месяц: {litres, hold_litres, lost_heads}} за период."""
    out = defaultdict(lambda: {'litres': 0.0, 'hold_litres': 0.0, 'lost_heads': 0})
    for date, litres, _ in volumes(data):
        if data.within(date):
            out[date[:7]]['litres'] += litres
    for month, litres in data.hold_losses.items():
        out[month]['hold_litres'] += litres
    for d in data.disposals.values():
        if d['type'] in LOST_TYPES and data.within(d['date']):
            out[d['date'][:7]]['lost_heads'] += 1
    return out


def last_days(data, values, days=30):
    """Выручка и потери за последние дни — для порогов оповещений."""
    cut = shift(data.end, -days)
    sessions = [v for v in volumes(data) if v[0] <= data.end]
    daily = sessions[-1][1] / sessions[-1][2] if sessions else 0
    yields = mean([t['milk'] for t in data.tests[sessions[-1][0]].values()]) if sessions else None
    held = 0.0
    for case in data.cases:
        if case['until'] and case['until'] > cut and case['date'] <= data.end:
            current, last = day(max(case['date'], shift(cut, 1))), day(min(case['until'], data.end))
            while current <= last:
                if data.milking(case['animal_id'], current.isoformat()):
                    held += yields or 0
                current += dt.timedelta(days=1)
    lost = sum(1 for d in data.disposals.values() if d['type'] in LOST_TYPES and cut < d['date'] <= data.end)
    return {'revenue': daily * days * values['price'], 'loss': held * values['price'] + lost * values['head'],
            'litres': daily * days, 'hold_litres': held, 'lost_heads': lost}
