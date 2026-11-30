"""Заготовки блоков ответа: интерфейс рисует их одинаково для всех вкладок."""
from contextvars import ContextVar

FULL = ContextVar('analytics_full_lists', default=False)  # выгрузка в CSV берёт списки целиком


def chart(key, title, labels, series, unit='', kind='line', note=None):
    """series: [(название, [значения])]; kind: line — линии, stack — столбики с накоплением, bars — рядом."""
    return {'kind': 'chart', 'id': key, 'type': kind, 'title': title, 'unit': unit, 'labels': labels, 'note': note,
            'series': [{'name': name, 'values': values, 'slot': i} for i, (name, values) in enumerate(series)]}


def table(key, title, columns, rows, note=None, empty='Записей за выбранный период нет', limit=100):
    if FULL.get():
        limit = len(rows)
    shown = rows[:limit]
    if len(rows) > limit:
        note = f'{note + " " if note else ""}Показаны первые {limit} строк из {len(rows)}.'
    return {'kind': 'table', 'id': key, 'title': title, 'columns': columns, 'rows': shown, 'total': len(rows),
            'note': note, 'empty': empty}


def stat(title, value, hint=None):
    return {'title': title, 'value': value, 'hint': hint}
