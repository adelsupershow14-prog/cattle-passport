"""Кто что видит: разделы паспорта, коды флагов, записи журнала и зона оператора.

Всё недоступное не отправляется клиенту: фильтрация только на сервере.
"""
from .. import flags
from .core import Forbidden, NotFound

SECTIONS = {
    'zootech': {'repro', 'calving', 'milk', 'movement', 'disposal', 'pedigree', 'completeness'},
    'vet': {'health', 'calving', 'movement', 'disposal'},
    'operator': {'repro', 'calving', 'milk', 'movement'},
    'manager': {'repro', 'calving', 'milk', 'health', 'movement', 'disposal', 'pedigree', 'completeness'},
}
CRITICAL = {'VT-01', 'VT-03'}  # риск для здоровья и молока — виден всем
RULES = {
    'manager': set(flags.RULES),
    'zootech': {r for r in flags.RULES if not r.startswith('VT-')} | CRITICAL,
    'vet': {r for r in flags.RULES if r.startswith('VT-')} | {'ID-01', 'ID-05', 'ST-02'},
    'operator': CRITICAL | {'ML-01', 'ML-02', 'ML-03', 'RP-01', 'CL-02'},
}
SECTION_ENTITIES = {
    'repro': {'insemination', 'pregnancy_check'}, 'calving': {'calving', 'calving_calf'}, 'milk': {'milk_test'},
    'health': {'health_case', 'treatment', 'vet_procedure'}, 'movement': {'movement'}, 'disposal': {'disposal'},
}
COMMON_EVENTS = ('Рождение', 'Поступление')  # видны всем ролям
EVENT_SECTION = {'Осеменение': 'repro', 'УЗИ': 'repro', 'Отёл': 'calving', 'Контрольная дойка': 'milk',
                 'Болезнь': 'health', 'Выздоровление': 'health', 'Ветмероприятие': 'health', 'Перемещение': 'movement', 'Выбытие': 'disposal'}
VET_SHEETS = ('Ветжурнал', 'Ветмероприятия')


def redact_issues(user, items):
    """Без доступа к ветданным — только сам факт риска: без вида исследования и комментариев ветврача."""
    if 'health' not in sections(user):
        for item in items:
            if item['rule'] == 'VT-01':
                item['message'] = 'положительный результат ветеринарного исследования: уточните у ветврача'
                for key in ('decision', 'resolution'):
                    if key in item:
                        item[key] = None
    return items


def sheet_visible(user, sheet):
    """Строки карантина: ветлисты — ветврачу, остальные — зоотехнику, руководителю всё."""
    if user.role == 'vet':
        return sheet in VET_SHEETS
    return user.role == 'manager' or sheet not in VET_SHEETS


def sections(user):
    return SECTIONS.get(user.role, set())


def rules(user):
    return RULES.get(user.role, set())


def marks(values):
    """Список «?, ?, …» для параметризованного IN. Пустой список ничего не находит."""
    return ', '.join('?' * len(values)) or 'NULL'


def entities(user):
    """Какие разделы журнала открыты роли."""
    out = {'animal', 'animal_identifier'}
    for s in sections(user):
        out |= SECTION_ENTITIES.get(s, set())
    if user.role in ('zootech', 'manager'):
        out |= {'bull', 'decision'}
    if user.can('settings.view'):
        out.add('setting')
    return out


def scope(user):
    """(условие на v_passport p, параметры). Ограничен только оператор: участок и свои записи."""
    if user.role != 'operator':
        return '1', []
    return (f"""(p.current_group IN ({marks(user.groups)}) OR p.animal_id IN
        (SELECT animal_id FROM audit_log WHERE user_id = ? AND channel = 'ui' AND animal_id IS NOT NULL))""",
            [*user.groups, user.id])


def in_zone(con, user, animal_id):
    if user.role != 'operator':
        return True
    return con.execute(f"""SELECT 1 FROM v_passport WHERE animal_id = ? AND current_group IN ({marks(user.groups)})""",
                       (animal_id, *user.groups)).fetchone() is not None


def require_animal(con, user, animal_id):
    condition, args = scope(user)
    if con.execute(f'SELECT 1 FROM v_passport p WHERE p.animal_id = ? AND {condition}',
                   (animal_id, *args)).fetchone() is None:
        if user.role == 'operator':  # не раскрываем, существует ли чужая карточка
            raise Forbidden('Животное вне вашего участка')
        raise NotFound('Животное не найдено')


def require_rule(user, rule):
    if rule not in rules(user):
        raise Forbidden('Этот раздел флагов недоступен вашей роли')
