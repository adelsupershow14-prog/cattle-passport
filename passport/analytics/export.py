"""Выгрузка вкладки аналитики в отчёт: печатный документ и CSV.

Отчёт строится из того же ответа, что и экран (dashboard.tab), поэтому права роли, участок и
фильтры действуют так же: в выгрузке не может оказаться того, чего пользователь не видит.
"""
import csv
import datetime as dt
import io

from .. import settings
from . import alerts, blocks, dashboard, factors, mastitis, scope
from . import run as run_module

PROJECT = 'Цифровой паспорт КРС'
FARM = 'ТОО «Якорь-СК», молочный комплекс (СКО)'
PERIOD_TITLES = {3: '3 месяца', 6: '6 месяцев', 12: '12 месяцев', 24: '2 года', 0: 'всё время'}
MILK = ('an_milk_drop_pct', 'an_milk_drop_litres', 'an_scc_share_pct')
DISPOSAL = ('an_disposal_min', 'an_disposal_ratio')
THRESHOLDS = {'productivity': MILK, 'milking': MILK, 'herd': DISPOSAL, 'maternity': DISPOSAL, 'health': (),
              'economy': ('fin_loss_limit', 'fin_income_min')}
PRICES = (('price', 'Цена литра молока, ₸'), ('cost', 'Себестоимость литра молока, ₸'),
          ('head', 'Оценка потери одного животного, ₸'))
LEVELS = {'critical': 'Важно', 'warning': 'Внимание'}


def _text(cell):
    """Ссылка на животное в отчёте — просто его номер."""
    return cell['text'] if isinstance(cell, dict) else cell


def _table(title, columns, rows, note=None, total=None, empty='Записей нет'):
    return {'kind': 'table', 'title': title, 'columns': columns, 'rows': [[_text(c) for c in r] for r in rows],
            'note': note, 'total': len(rows) if total is None else total, 'empty': empty}


def _chart(block):
    """График в отчёте — таблица его значений."""
    series = block['series']
    filled = any(v for s in series for v in s['values'])
    rows = [[label, *[s['values'][i] for s in series]] for i, label in enumerate(block['labels'])] if filled else []
    title = f"{block['title']}, {block['unit']}" if block['unit'] else block['title']
    first = 'Название' if block['type'] == 'rank' else 'Период'
    return _table(title, [first, *[s['name'] for s in series]], rows, block['note'], empty='Нет данных за период')


def _factors(block):
    out = []
    for part in block['blocks']:
        litres = any(i['litres'] is not None for i in part['items'])
        columns = ['Что происходило', 'Подробности'] + (['Вклад в изменение, л'] if litres else []) + ['Животные']
        rows = []
        for item in part['items']:
            animals = ', '.join(_text(a) for a in item['animals'])
            rows.append([item['factor'], item['text']] + ([item['litres']] if litres else []) + [animals or '—'])
        out.append({'title': part['title'], 'columns': columns, 'rows': rows, 'facts': part['facts']})
    return {'kind': 'factors', 'title': block['title'], 'disclaimer': block['disclaimer'], 'note': block.get('note'),
            'blocks': out, 'empty': block.get('empty') or 'Заметных изменений нет'}


def _thresholds(con, user, name):
    keys = THRESHOLDS[name] + (DISPOSAL if name == 'health' and user.role == 'vet' else ())
    described = {s['key']: s for s in settings.describe(con)}
    out = []
    for key in keys:
        s = described[key]
        value = s['value'] if s['value'] else 'выключено'
        state = '' if not s['confirm'] else 'подтверждён' if s['confirmed'] else 'не подтверждён специалистом'
        out.append([s['label'], value, state])
    return out


def build(con, user, name, months='', group='', given=None, full=False, now=None):
    """Отчёт по вкладке. full — все строки списков (для CSV), иначе столько же, сколько на экране."""
    token = blocks.FULL.set(full)
    try:
        data = dashboard.tab(con, user, name, months, group, given)  # здесь проверяются роль, вкладка и участок
        old_report = run_module(con, user, 'mastitis') if name == 'health' and user.can('analytics.report') else None
    finally:
        blocks.FULL.reset(token)
    now = now or dt.datetime.now()
    if data['group']:
        where = f"группа «{data['group']}»"
    elif user.role == 'operator':
        where = 'участок: ' + ', '.join(data['groups'])
    else:
        where = 'весь комплекс'
    meta = [['Раздел', f"Аналитика → {data['title']}"],
            ['Сформирован', now.strftime('%d.%m.%Y %H:%M')],
            ['Пользователь', user.full_name or user.login],
            ['Роль', dashboard.profile(user)],
            ['Период', f"{PERIOD_TITLES[data['months']]}: {data['period']}"],
            ['Фильтр по группам', where]]
    parameters, sections = [], []
    for block in data['sections']:
        if block['kind'] == 'chart':
            sections.append(_chart(block))
        elif block['kind'] == 'table':
            sections.append(_table(block['title'], block['columns'], block['rows'], block['note'], block['total'],
                                   block['empty']))
        elif block['kind'] == 'factors':
            sections.append(_factors(block))
        elif block['kind'] == 'money':
            for key, label in PRICES:
                value = block['values'][key]
                source = 'не задана' if not value else \
                    'из настроек' if value == block['saved'][key] else 'введена только для этого расчёта'
                parameters.append([label, value or '—', source])
    if old_report:
        sections.append(_table(old_report['title'], old_report['columns'], old_report['rows'],
                               ' '.join(old_report['notes'] + old_report.get('how', []))))
    notes = list(data['notes'])
    if name == 'economy':
        notes.append('Денежные оповещения считаются по ценам и порогам, сохранённым в настройках.')
    found = [{'level': LEVELS[a['level']], 'title': a['title'], 'fact': a['fact'], 'threshold': a['threshold'],
              'group': a['group'], 'total': a['total'], 'animals': ', '.join(_text(x) for x in a['animals'])}
             for a in data['alerts']]
    return {'project': PROJECT, 'farm': FARM, 'tab': name, 'title': data['title'], 'meta': meta,
            'parameters': parameters, 'thresholds': _thresholds(con, user, name),
            'stats': [[s['title'], s['value'], s['hint']] for s in data['stats']], 'alerts': found,
            'sections': sections, 'notes': notes, 'disclaimer': factors.DISCLAIMER,
            'filename': f'analytics-{name}-{now:%Y%m%d-%H%M}'}


def _csv_cell(value):
    if value is None:
        return ''
    if isinstance(value, float):  # русский Excel ждёт запятую, иначе «3.4» превращается в дату
        return str(int(value)) if value.is_integer() else str(value).replace('.', ',')
    if isinstance(value, str) and value[:1] in ('=', '+', '-', '@', '\t', '\r'):
        return "'" + value  # защита от формул при открытии в Excel
    return value


def to_csv(report):
    """CSV с разделителем «;» и меткой UTF-8, чтобы Excel правильно открыл кириллицу."""
    out = io.StringIO()
    writer = csv.writer(out, delimiter=';', lineterminator='\r\n')
    row = lambda *cells: writer.writerow([_csv_cell(c) for c in cells])

    def section(title, columns=None, rows=(), empty=None):
        writer.writerow([])
        row(title)
        if rows:
            if columns:
                row(*columns)
            for cells in rows:
                row(*cells)
        elif empty:
            row(empty)

    row(report['project'])
    row(report['farm'])
    for pair in report['meta']:
        row(*pair)
    if report['parameters']:
        section('Параметры расчёта', ['Параметр', 'Значение', 'Источник'], report['parameters'])
    if report['thresholds']:
        section('Пороги оповещений', ['Порог', 'Значение', 'Состояние'], report['thresholds'])
    section('Ключевые показатели', ['Показатель', 'Значение', 'Пояснение'], report['stats'], 'Нет данных')
    section('Оповещения', ['Уровень', 'Что произошло', 'Факт', 'Порог', 'Группа', 'Голов', 'Животные (первые)'],
            [[a['level'], a['title'], a['fact'], a['threshold'], a['group'], a['total'], a['animals']]
             for a in report['alerts']], 'Пороги оповещений не превышены')
    for block in report['sections']:
        if block['kind'] == 'table':
            section(block['title'], block['columns'], block['rows'], block['empty'])
            if block['note']:
                row('Примечание', block['note'])
            continue
        section(block['title'], empty=None if block['blocks'] else block['empty'])
        row(block['disclaimer'])
        if block['note']:
            row('Примечание', block['note'])
        for part in block['blocks']:
            section(part['title'], part['columns'], part['rows'], 'Заметных различий нет')
            for fact in part['facts']:
                row('Факт', fact)
    if report['notes']:
        section('Примечания', rows=[[n] for n in report['notes']])
    section(report['disclaimer'])
    return '﻿'.encode('utf-8') + out.getvalue().encode('utf-8')
