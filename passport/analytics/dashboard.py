"""Раздел «Аналитика»: список вкладок роли с оповещениями и содержимое одной вкладки. Только чтение."""
from contextlib import contextmanager

from ..service.core import Invalid
from . import alerts, factors, scope
from .data import Data, human
from .tabs import BUILDERS, PERIODS, economy

PROFILES = {'manager': 'Руководитель', 'zootech': 'Зоотехник', 'vet': 'Ветврач'}


@contextmanager
def _read_only(con):
    con.execute('PRAGMA query_only = ON')
    try:
        yield
    finally:
        con.execute('PRAGMA query_only = OFF')


def profile(user):
    if user.role != 'operator':
        return PROFILES.get(user.role, user.role)
    names = {'milking': 'Оператор дойки', 'maternity': 'Оператор родильного'}
    return ' и '.join(names[t] for t in scope.tabs(user)) or 'Оператор без участка аналитики'


def _months(value):
    if value in (None, ''):
        return 12
    try:
        months = int(value)
    except (TypeError, ValueError):
        months = -1
    if months not in PERIODS:
        raise Invalid('Период: 3, 6, 12, 24 месяца или 0 — всё время')
    return months


def overview(con, user):
    """Вкладки роли и все действующие оповещения этих вкладок."""
    with _read_only(con):
        data = Data(con, user)
        found, seen = [], set()
        for tab in scope.tabs(user):
            for a in alerts.for_tab(data, tab, scope.selected_groups(user, tab, '')):
                if a['key'] not in seen:
                    seen.add(a['key'])
                    found.append(a)
    found.sort(key=lambda a: a['level'] != 'critical')
    return {'profile': profile(user), 'as_of': data.end, 'alerts': found,
            'tabs': [{'id': t, 'title': scope.TITLES[t], 'groups': list(scope.tab_groups(user, t))}
                     for t in scope.tabs(user)]}


def tab(con, user, name, months='', group='', given=None):
    scope.require_tab(user, name)
    groups = scope.selected_groups(user, name, group)
    months = _months(months)
    with _read_only(con):
        data = Data(con, user, months)
        content = economy(data, None, given) if name == 'economy' else BUILDERS[name](data, groups)
        found = alerts.for_tab(data, name, groups)
    return {'id': name, 'title': scope.TITLES[name], 'months': months, 'group': group,
            'groups': [] if name == 'economy' else list(scope.tab_groups(user, name)),
            'period': f'{human(data.start)} — {human(data.end)}', 'alerts': found,
            'disclaimer': factors.DISCLAIMER, 'notes': [], **content}
