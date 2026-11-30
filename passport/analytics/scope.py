"""Кому какие вкладки аналитики открыты и что из них нельзя показывать.

Пять профилей на четыре роли: оператор дойки и оператор родильного — одна роль «Оператор»,
различаются назначенными участками. Всё закрытое не попадает в ответ сервера.
"""
from .. import normalize as n
from ..service import access
from ..service.core import Forbidden, Invalid

MILKING = ('Раздой', 'Дойное 1', 'Дойное 2')
MATERNITY = ('Сухостой', 'Родильное', 'Новотельные', 'Профилакторий')
TITLES = {'productivity': 'Производительность и надои', 'herd': 'Количество и движение скота',
          'health': 'Здоровье и риски', 'economy': 'Экономика и контроль',
          'milking': 'Мой участок: дойка', 'maternity': 'Мой участок: родильное'}
ROLE_TABS = {'manager': ('productivity', 'herd', 'health', 'economy'), 'zootech': ('productivity', 'herd'),
             'vet': ('health',)}
# Причины выбытия, которые не раскрывают диагноз. Всё остальное считается ветеринарной причиной.
SAFE_REASONS = ('реализац', 'продуктивн', 'яловост', 'бесплоди', 'племя', 'возраст', 'экстерьер')
HIDDEN_REASON = 'ветеринарная причина (уточните у ветврача)'


def tabs(user):
    if user.role != 'operator':
        return ROLE_TABS.get(user.role, ())
    return tuple(tab for tab, groups in (('milking', MILKING), ('maternity', MATERNITY))
                 if set(groups) & set(user.groups))


def require_tab(user, tab):
    if tab not in tabs(user):
        raise Forbidden('Эта вкладка аналитики недоступна вашей роли')


def tab_groups(user, tab):
    """Группы, по которым пользователь может смотреть вкладку."""
    if user.role == 'operator':
        own = MILKING if tab == 'milking' else MATERNITY
        return tuple(g for g in own if g in user.groups)
    return tuple(dict.fromkeys(n.GROUPS.values()))


def selected_groups(user, tab, group):
    """None — весь комплекс; иначе множество групп, которыми ограничены расчёты."""
    allowed = tab_groups(user, tab)
    if group:
        if group not in dict.fromkeys(n.GROUPS.values()):
            raise Invalid('Неизвестная группа')
        if group not in allowed:
            raise Forbidden('Группа вне вашего участка')
        return {group}
    return set(allowed) if user.role == 'operator' else None


def health(user):
    return 'health' in access.sections(user)


def milk(user):
    return 'milk' in access.sections(user)


def safe_reason(reason):
    text = (reason or '').lower()
    return any(part in text for part in SAFE_REASONS)


def reason(user, text):
    """Причина выбытия в том виде, в каком её можно показать роли."""
    if not text:
        return 'причина не указана'
    return text if health(user) or safe_reason(text) else HIDDEN_REASON
