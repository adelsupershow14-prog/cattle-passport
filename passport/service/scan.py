"""Что открыть по считанному QR-коду или набранному вручную номеру.

Содержимое QR — недоверенный ввод. Из ссылки берётся только маршрут внутри приложения
(адрес сайта не учитывается и никуда не открывается), а доступ к животному проверяется
теми же правилами ролей, что и в паспорте.
"""
import re
from urllib.parse import unquote

from . import access, fast, queries
from .core import Invalid

MAX_CODE = 500
ROUTE = re.compile(r'#/(animal|fast|scan)/([^/?#\s]+)/?(?:\?[^#\s]*)?$')
FOREIGN = 'Этот QR-код не относится к паспорту КРС'
TARGETS = ('passport', 'fast')


def parse(code):
    """(куда просит ссылка или None, вид номера: id | INJ | INV | any, значение)."""
    code = str(code or '').strip()
    if not code:
        raise Invalid('Введите инв. №, ИНЖ или кличку')
    if len(code) > MAX_CODE:
        raise Invalid(FOREIGN)
    target = None
    if '#/' in code:
        found = ROUTE.search(code)
        if not found:
            raise Invalid(FOREIGN)
        kind, value = found.groups()
        if kind != 'scan':
            if not re.fullmatch(r'[0-9]{1,15}', value) or int(value) == 0:
                raise Invalid(FOREIGN)
            return ('fast' if kind == 'fast' else 'passport'), 'id', int(value)
        code = unquote(value).strip()
    elif '://' in code or re.match(r'(?i)(www\.|javascript:|data:|mailto:|tel:)', code):
        raise Invalid(FOREIGN)
    prefix = re.match(r'(?i)(INJ|INV):\s*(.+)$', code)
    if prefix:
        return target, prefix[1].upper(), prefix[2].strip()[:100]
    if not code or any(ord(c) < 32 for c in code):
        raise Invalid(FOREIGN)
    return target, 'any', code[:100]


def _exact(con, user, kind, value):
    """Точные совпадения номера или клички среди животных, видимых пользователю."""
    scope, args = access.scope(user)
    compact = re.sub(r'\s', '', value).upper().translate(str.maketrans('КТ', 'KT'))
    conditions, values = [], []
    if kind in ('INJ', 'any'):
        conditions.append('p.inj = ?')
        values.append(compact)
    if kind in ('INV', 'any'):
        conditions.append('p.inv = ?')
        values.append(value)
    if kind == 'any':
        conditions.append('norm(p.name) = norm(?)')
        values.append(value)
    return [r[0] for r in con.execute(
        f"""SELECT p.animal_id FROM v_passport p WHERE {scope} AND ({' OR '.join(conditions)})
            ORDER BY p.status <> 'в стаде', p.animal_id LIMIT 20""", [*args, *values])]


def _destination(con, user, animal_id, target):
    """Паспорт или быстрое внесение: второе — только если роль вносит события и животное в стаде."""
    r = con.execute("""SELECT animal_id, inv, inj, name, status, current_group, record_state FROM v_passport
        WHERE animal_id = ?""", (animal_id,)).fetchone()
    item = {k: r[k] for k in ('animal_id', 'inv', 'inj', 'name', 'status', 'current_group')}
    note = None
    if target == 'fast':
        if not fast.SCENARIOS.get(user.role):
            note = 'Ваша роль не вносит события: открыт паспорт'
        elif r['status'] != 'в стаде' or r['record_state'] not in ('active', 'stub'):
            note = 'Быстрое внесение недоступно для этой карточки: открыт паспорт'
        else:
            return {**item, 'route': f'#/fast/{animal_id}', 'note': None}
    return {**item, 'route': f'#/animal/{animal_id}', 'note': note}


def resolve(con, user, code, target='passport'):
    """exact=True и одно совпадение — можно переходить сразу; иначе пользователь выбирает сам."""
    if target not in TARGETS:
        raise Invalid('Неизвестный режим открытия')
    wanted, kind, value = parse(code)
    target = wanted or target
    exact = True
    if kind == 'id':
        merged = con.execute('SELECT merged_into_id FROM animal WHERE id = ?', (value,)).fetchone()
        animal_id = merged[0] if merged and merged[0] else value
        access.require_animal(con, user, animal_id)  # 403 оператору вне участка, иначе 404
        found = [animal_id]
    else:
        found = _exact(con, user, kind, value)
        if not found and kind == 'any':  # часть номера или клички: только предложить варианты
            exact = False
            found = [r['animal_id'] for r in queries.search(con, user, value, limit=8)['items']]
    return {'exact': exact, 'matches': [_destination(con, user, i, target) for i in found]}
