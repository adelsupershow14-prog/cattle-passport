"""Групповой ввод вакцинаций и исследований.

Одна операция — одна транзакция: записываются все выбранные животные или никто. Каждая запись —
обычное ветмероприятие животного: свой след в журнале, исправление и отмена в паспорте.
Всю операцию можно отменить целиком.
"""
import datetime as dt
import re

from .. import db, normalize as n, settings
from . import access, events, fast, records
from .core import Blocked, Forbidden, Invalid, NotFound, as_id, require_text, rows, writing

MAX_ANIMALS = 500
HERD = "p.status = 'в стаде' AND p.record_state IN ('active','stub')"
COMMON_RESULTS = ('NEG', 'UNKNOWN')  # «положительно» — только отметкой у конкретного животного
RESULTS = ('NEG', 'POS', 'UNKNOWN')


def _can_view(user):
    if not (user.can('event.vet_procedure') or user.can('record.cancel_any')):
        raise Forbidden('Групповой ввод ведёт ветврач')


def _human(date):
    return '.'.join(reversed(date.split('-')))


def _procedure(con, user, name):
    found = next((p for p in fast.config(con, user)['procedures'] if p['name'] == name), None)
    if not found:
        raise Invalid('Выберите мероприятие из списка')
    return found


def _date(value):
    try:
        date = n.date(value)
    except n.Bad as e:
        raise Invalid(str(e))
    if date > dt.date.today().isoformat():
        raise Invalid('Дата в будущем')
    return date


def options(con, user):
    """Группы стада и мероприятия для формы."""
    user.require('event.vet_procedure')
    cfg = fast.config(con, user)
    found = rows(con.execute(f"""SELECT current_group AS name, count(*) AS count FROM v_passport p
        WHERE {HERD} AND current_group IS NOT NULL GROUP BY 1 ORDER BY 1"""))
    return {'groups': found, 'procedures': cfg['procedures'], 'today': cfg['today']}


def animals(con, user, group, kind, date):
    """Животные группы с причинами, почему кого-то нельзя или стоит ли не включать."""
    user.require('event.vet_procedure')
    procedure = _procedure(con, user, kind)
    date = _date(date)
    cfg = settings.load(con)
    interval = next((i for name, i, _ in settings.vaccination_plan(con) if name == kind), None)
    scope, args = access.scope(user)
    found = con.execute(f"""SELECT p.animal_id, p.inv, p.inj, p.name, p.birth_date,
            (SELECT max(v.date) FROM vet_procedure v WHERE v.animal_id = p.animal_id AND v.type = ?) AS last,
            EXISTS (SELECT 1 FROM vet_procedure v WHERE v.animal_id = p.animal_id AND v.type = ? AND v.date = ?) AS done
        FROM v_passport p WHERE {HERD} AND p.current_group = ? AND {scope}
        ORDER BY CAST(p.inv AS INTEGER), p.animal_id""", (kind, kind, date, group, *args)).fetchall()
    if not found:
        raise Invalid('В этой группе нет животных в стаде')
    items = []
    for r in found:
        blocked, warnings = None, []
        if r['done']:
            blocked = 'это мероприятие на эту дату уже записано'
        elif r['birth_date'] > date:
            blocked = 'родилось позже этой даты'
        else:
            age = (dt.date.fromisoformat(date) - dt.date.fromisoformat(r['birth_date'])).days
            if procedure['vaccination'] and age < cfg['vacc_min_age_days']:
                warnings.append(f'младше {cfg["vacc_min_age_days"]} дн.')
            if procedure['vaccination'] and interval and r['last']:
                passed = (dt.date.fromisoformat(date) - dt.date.fromisoformat(r['last'])).days
                if 0 < passed < interval / 2:
                    warnings.append(f'прививали {passed} дн. назад')
        items.append({'animal_id': r['animal_id'], 'inv': r['inv'], 'inj': r['inj'], 'name': r['name'],
                      'last': r['last'], 'blocked': blocked, 'warnings': warnings})
    return {'group': group, 'type': kind, 'date': date, 'vaccination': procedure['vaccination'], 'items': items}


def _entry(con, row, user):
    """Состояние операции по журналу: сколько записей действует, исправлено и отменено."""
    active = edited = 0
    items = con.execute('SELECT record_id, audit_id FROM group_entry_item WHERE entry_id = ?', (row['id'],)).fetchall()
    for item in items:
        later = [a[0] for a in con.execute(
            """SELECT action FROM audit_log WHERE entity = 'vet_procedure' AND entity_id = ? AND id > ?
               AND channel IN ('ui','reversal','rollback') ORDER BY id""", (item['record_id'], item['audit_id']))]
        if any(a in ('cancel', 'rollback_delete') for a in later):
            continue
        active += 1
        edited += 'update' in later
    owner = row['user_id'] == user.id and user.can('event.vet_procedure')
    return {'id': row['id'], 'group': row['group_name'], 'type': row['type'], 'date': row['date'],
            'product': row['product'], 'series': row['series'], 'created_at': row['created_at'], 'author': row['author'],
            'total': len(items), 'active': active, 'edited': edited,
            'can_cancel': active > edited and (owner or user.can('record.cancel_any'))}


ENTRY_SQL = """SELECT g.*, coalesce(u.full_name, u.login) AS author FROM group_entry g
    JOIN app_user u ON u.id = g.user_id"""


def recent(con, user, limit=20):
    """Свои операции; руководитель видит все."""
    _can_view(user)
    where, args = ('1', []) if user.can('audit.all') else ('g.user_id = ?', [user.id])
    found = con.execute(f'{ENTRY_SQL} WHERE {where} ORDER BY g.id DESC LIMIT ?', [*args, limit]).fetchall()
    return {'items': [_entry(con, r, user) for r in found]}


def _saved(con, user, request_id):
    row = con.execute(f'{ENTRY_SQL} WHERE g.user_id = ? AND g.request_id = ?', (user.id, request_id)).fetchone()
    return row and _entry(con, row, user)


def _request(data, procedure):
    """Проверить список животных и результаты: {animal_id: результат}."""
    ids = data.get('animal_ids')
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_ANIMALS:
        raise Invalid(f'Выберите от 1 до {MAX_ANIMALS} животных')
    ids = [as_id(i, 'животное') for i in ids]
    if len(set(ids)) != len(ids):
        raise Invalid('Животное указано дважды')
    if data.get('expected_count') != len(ids):
        raise Invalid('Число животных не совпадает с подтверждённым: проверьте список ещё раз')
    marks = data.get('results') or {}
    if not isinstance(marks, dict):
        raise Invalid('Неверный формат результатов')
    if procedure['vaccination']:
        if marks:
            raise Invalid('У вакцинации нет результата исследования')
        return {i: 'NA' for i in ids}
    common = data.get('result')
    if common not in COMMON_RESULTS:
        raise Invalid('Выберите общий результат: «отрицательно» или «пока не известен»')
    chosen = {str(i) for i in ids}
    if any(key not in chosen or value not in RESULTS for key, value in marks.items()):
        raise Invalid('Результат указан для невыбранного животного или с неизвестным значением')
    return {i: marks.get(str(i), common) for i in ids}


def save(con, user, data):
    """data: group, type, date, product, series, result, results{id: результат}, animal_ids, expected_count, request_id."""
    user.require('event.vet_procedure')
    request_id = data.get('request_id')
    if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9-]{8,64}', request_id):
        raise Invalid('Нет идентификатора отправки: обновите страницу')
    # повторная отправка той же формы (плохая связь, двойное нажатие) не создаёт дублей
    done = _saved(con, user, request_id)
    if done:
        return {'entry': done, 'repeated': True}
    group = require_text(data.get('group'), 'группу', 100)
    procedure = _procedure(con, user, data.get('type'))
    date = _date(data.get('date'))
    product, series = (str(data.get(k) or '').strip()[:200] or None for k in ('product', 'series'))
    if procedure['vaccination'] and not (product and series):
        raise Invalid('Для вакцинации укажите препарат и серию')
    results = _request(data, procedure)
    reason = f'Групповой ввод: {procedure["name"]}, группа «{group}»'
    with writing(con, user, reason):
        if _saved(con, user, request_id):
            raise Blocked('Эта операция уже сохранена')
        entry = db.insert(con, 'group_entry', dict(user_id=user.id, request_id=request_id, group_name=group,
                          type=procedure['name'], date=date, product=product, series=series))
        problems = []
        for animal_id, result in results.items():
            access.require_animal(con, user, animal_id)
            p = con.execute(f"""SELECT p.inv, p.current_group, ({HERD}) AS here FROM v_passport p
                WHERE p.animal_id = ?""", (animal_id,)).fetchone()
            label = f'№ {p["inv"] or animal_id}'
            if not p['here'] or p['current_group'] != group:
                problems.append(f'{label}: уже не в группе «{group}»')
                continue
            if con.execute('SELECT 1 FROM vet_procedure WHERE animal_id = ? AND type = ? AND date = ?',
                           (animal_id, procedure['name'], date)).fetchone():
                problems.append(f'{label}: это мероприятие на {_human(date)} уже записано')
                continue
            try:
                _, record_id = events.Entry(con, user, animal_id, dict(
                    date=date, type=procedure['name'], product=product, series=series, result=result)).vet_procedure()
            except (Invalid, NotFound, n.Bad) as e:
                problems.append(f'{label}: {e}')
                continue
            audit_id = con.execute('SELECT max(id) FROM audit_log').fetchone()[0]
            db.insert(con, 'group_entry_item', dict(entry_id=entry, animal_id=animal_id, record_id=record_id,
                      audit_id=audit_id))
        if problems:  # откатывается вся операция
            more = [f'…и ещё {len(problems) - 20}'] if len(problems) > 20 else []
            raise Blocked('Ничего не сохранено: обновите список животных', problems[:20] + more)
    return {'entry': _saved(con, user, request_id), 'repeated': False}


def cancel(con, user, entry_id, data):
    """Отменить все записи операции одной транзакцией. Исправленные вручную остаются."""
    _can_view(user)
    reason = require_text(data.get('reason'), 'причину отмены')
    with writing(con, user, reason, channel='reversal'):
        row = con.execute(f'{ENTRY_SQL} WHERE g.id = ?', (entry_id,)).fetchone()
        if row is None or (row['user_id'] != user.id and not user.can('record.cancel_any')):
            raise NotFound('Операция не найдена')
        removed = kept = 0
        for item in con.execute('SELECT * FROM group_entry_item WHERE entry_id = ?', (entry_id,)).fetchall():
            later = [a[0] for a in con.execute(
                """SELECT action FROM audit_log WHERE entity = 'vet_procedure' AND entity_id = ? AND id > ?
                   AND channel IN ('ui','reversal','rollback')""", (item['record_id'], item['audit_id']))]
            if any(a in ('cancel', 'rollback_delete') for a in later):
                continue  # уже отменена; её номер мог достаться другой записи
            if 'update' in later:
                kept += 1
                continue
            records.remove(con, user, 'vet_procedure', item['record_id'], reason)
            removed += 1
        if not removed:
            raise Invalid('Отменять нечего: записи уже отменены или исправлены вручную')
    return {'ok': True, 'removed': removed, 'kept': kept}
