"""Настраиваемые пороги и правила.

Значения по умолчанию — в settings_defaults.json, изменения специалистов — в таблице
setting (с журналом). Значение считается предложением, пока его не подтвердили.
"""
import datetime as dt
import json
from pathlib import Path

DEFAULTS = {d['key']: d for d in json.loads(
    (Path(__file__).parent / 'settings_defaults.json').read_text(encoding='utf-8'))}


def load(con):
    values = {k: d['value'] for k, d in DEFAULTS.items()}
    for row in con.execute('SELECT key, value FROM setting'):
        if row['key'] in values:
            values[row['key']] = json.loads(row['value'])
    return values


def describe(con):
    stored = {r['key']: r for r in con.execute('SELECT * FROM setting')}
    out = []
    for key, d in DEFAULTS.items():
        row = stored.get(key)
        out.append({**d, 'default': d['value'], 'value': json.loads(row['value']) if row else d['value'],
                    'confirmed': bool(row and row['confirmed'])})
    return out


def parse(key, value):
    """Проверить тип и допустимость нового значения."""
    if key not in DEFAULTS:
        raise ValueError(f'неизвестная настройка: {key}')
    kind = DEFAULTS[key]['type']
    if kind == 'bool':
        if not isinstance(value, bool):
            raise ValueError('нужно да или нет')
        return value
    if kind == 'date':
        return None if value in (None, '') else dt.date.fromisoformat(str(value)).isoformat()
    limit = DEFAULTS[key].get('max', 3650)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= limit:
        raise ValueError(f'нужно число от 0 до {limit}')
    if kind == 'int' and value != int(value):
        raise ValueError('нужно целое число')
    return int(value) if kind == 'int' else value


def vaccination_plan(con):
    """[(мероприятие, интервал в днях, подтверждён ли)]"""
    return [(d['key'].split(':', 1)[1], d['value'], d['confirmed'])
            for d in describe(con) if d['key'].startswith('interval:') and d['value']]


def milk_value(kg, cfg):
    return kg if kg is not None and cfg['milk_min_kg'] < kg < cfg['milk_max_kg'] else None


def milk_hold_until(date, course_days, hold_days, cfg):
    if not hold_days:
        return None
    course = max((course_days or 1) - 1, 0) if cfg['milk_hold_from_last_dose'] else 0
    days = course + hold_days + cfg['milk_hold_extra_days']
    return (dt.date.fromisoformat(date) + dt.timedelta(days=days)).isoformat()
