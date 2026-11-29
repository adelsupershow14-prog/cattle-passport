"""«Быстрое внесение»: поиск, карточка подтверждения, сценарии по ролям.

Проверки и запись — те же, что в events.py; здесь только то, что нужно у стойла.
"""
import datetime as dt
import re

from .. import normalize as n, settings
from . import access, events
from .core import Blocked, Forbidden, Invalid, NotFound, as_id, rows

# роль -> сценарии экрана. Это подмножество того, что роли разрешено в паспорте.
SCENARIOS = {
    'vet': [('health', 'Заболевание / Лечение'), ('recovery', 'Выздоровление'),
            ('vet_procedure', 'Вакцинация / Исследование')],
    'zootech': [('insemination', 'Осеменение'), ('pregnancy_check', 'Результат УЗИ'),
                ('movement', 'Перевод между группами')],
    'operator': [('calving', 'Отёл'), ('milk_test', 'Контрольная дойка')],
    'manager': [],
}
TITLES = {key: title for items in SCENARIOS.values() for key, title in items}
FEMALE_ONLY = {'insemination', 'pregnancy_check', 'calving', 'milk_test'}
VACCINE_PREFIX = 'Вакцинация'


def _today():
    return dt.date.today().isoformat()


def config(con, user):
    cfg = settings.load(con)
    allowed = access.sections(user)
    keys = {k for k, _ in SCENARIOS.get(user.role, [])}
    procedures = []
    if 'vet_procedure' in keys:
        names = sorted({*(r[0] for r in con.execute('SELECT DISTINCT type FROM vet_procedure')),
                        *(k for k, *_ in settings.vaccination_plan(con))})
        for name in names:  # препарат и серия из последней записи этого вида — чтобы не набирать
            last = con.execute('SELECT product, series FROM vet_procedure WHERE type = ? ORDER BY date DESC, id DESC LIMIT 1',
                               (name,)).fetchone()
            procedures.append({'name': name, 'vaccination': name.startswith(VACCINE_PREFIX),
                               'product': last['product'] if last else None,
                               'series': last['series'] if last else None})
    return {
        'scenarios': [{'key': k, 'title': t} for k, t in SCENARIOS.get(user.role, [])],
        'today': _today(),
        'author': user.full_name or user.login,
        'groups': list(dict.fromkeys(n.GROUPS.values())) if 'movement' in keys else [],
        'bulls': rows(con.execute('SELECT id, code, name FROM bull ORDER BY name')) if 'insemination' in keys else [],
        'diagnoses': list(dict.fromkeys(n.DIAGNOSES.values())) if 'health' in allowed else [],
        'drugs': [r[0] for r in con.execute(
            'SELECT drug FROM treatment GROUP BY drug ORDER BY count(*) DESC LIMIT 12')] if 'health' in keys else [],
        'procedures': procedures,
        'milk_hold_rule': {'from_last_dose': cfg['milk_hold_from_last_dose'], 'extra_days': cfg['milk_hold_extra_days']},
    }


def search(con, user, q, limit=8):
    """Только животные в стаде, видимые пользователю. Точный инв. № — первым."""
    q = (q or '').strip()[:40]
    if not q:
        return {'items': []}
    scope, args = access.scope(user)
    digits = re.fullmatch(r'\d+', q)
    compact = re.sub(r'\s', '', q).upper().translate(str.maketrans('КТ', 'KT'))
    if digits:
        # инв. № — по началу; ушную бирку удобно набирать по последним цифрам
        match = """(p.inv LIKE ? OR (length(?) >= 4 AND p.inj LIKE ?))"""
        match_args = [q + '%', q, '%' + q]
    elif re.match(r'(KZ|T\d)', compact):
        match, match_args = 'instr(p.inj, ?) > 0', [compact]
    else:
        match, match_args = 'instr(norm(p.name), norm(?)) > 0', [q]
    found = con.execute(f"""SELECT p.animal_id, p.inv, p.inj, p.name, p.sex, p.current_group FROM v_passport p
        WHERE p.status = 'в стаде' AND p.record_state IN ('active','stub') AND {scope} AND {match}
        ORDER BY p.inv = ? DESC, p.inv LIKE ? DESC, CAST(p.inv AS INTEGER) LIMIT ?""",
                        [*args, *match_args, q, q + '%', limit + 1]).fetchall()
    return {'items': rows(found[:limit]), 'more': len(found) > limit}


def active_cases(con, animal_id):
    """Незакрытые случаи: введённые в системе — до закрытия, из файла — пока не истёк срок."""
    window = settings.load(con)['active_case_days']
    found = rows(con.execute("""SELECT h.id AS case_id, h.date, h.raw_text, h.source,
            group_concat(t.drug, ', ') AS drugs, max(t.milk_hold_until) AS hold_until,
            max(date(h.date, '+' || max(coalesce(t.course_days, 1) - 1, 0) || ' days')) AS course_end
        FROM health_case h JOIN treatment t ON t.case_id = h.id
        WHERE h.animal_id = ? AND h.recovered_on IS NULL GROUP BY h.id ORDER BY h.date DESC, h.id DESC""", (animal_id,)))
    limit = (dt.date.fromisoformat(_today()) - dt.timedelta(days=window)).isoformat()
    return [c for c in found
            if c['source'] == 'manual' or max(c['course_end'] or c['date'], c['hold_until'] or '') >= limit]


def milk_hold(con, animal_id):
    until = con.execute("""SELECT max(t.milk_hold_until) FROM treatment t JOIN health_case h ON h.id = t.case_id
        WHERE h.animal_id = ? AND h.date <= ?""", (animal_id, _today())).fetchone()[0]
    if until and until >= _today():
        return {'active': True, 'until': until}
    # срок по сегодняшней дате истёк, но по дате журнала флаг ещё открыт: показать, чтобы проверили
    flagged = con.execute("""SELECT max(t.milk_hold_until) FROM dq_issue q JOIN treatment t ON t.id = q.ref
        WHERE q.animal_id = ? AND q.rule = 'VT-03' AND q.status = 'open'""", (animal_id,)).fetchone()[0]
    return {'active': False, 'until': flagged}


def card(con, user, animal_id):
    access.require_animal(con, user, animal_id)
    p = con.execute('SELECT * FROM v_passport WHERE animal_id = ?', (animal_id,)).fetchone()
    if p is None or p['status'] != 'в стаде' or p['record_state'] == 'suspect_duplicate':
        raise Invalid('Быстрое внесение доступно только для животных в стаде с подтверждённой карточкой')
    cases = active_cases(con, animal_id)
    positive = con.execute("""SELECT message FROM dq_issue WHERE animal_id = ? AND rule = 'VT-01' AND status = 'open'""",
                           (animal_id,)).fetchall()
    detailed = 'health' in access.sections(user)
    details = []
    if positive:
        details += [m[0] for m in positive] if detailed else ['положительное исследование: уточните у ветврача']
    if detailed:
        details += [f"{c['raw_text']} с {c['date']}" for c in cases]
    status = 'risk' if positive else 'treatment' if cases else 'clear'
    title = {'risk': 'Положительное исследование', 'treatment': 'На лечении',
             'clear': 'Активных лечений в системе нет'}[status]
    out = {
        'animal_id': animal_id, 'inv': p['inv'], 'inj': p['inj'], 'name': p['name'], 'sex': p['sex'],
        'group': p['current_group'], 'birth_date': p['birth_date'], 'lactation_no': p['lactation_no'],
        'last_calving': p['last_calving'],
        'vet': {'status': status, 'title': title, 'details': details},
        'hold': milk_hold(con, animal_id),
        'scenarios': [],
    }
    pending = []
    if any(k == 'pregnancy_check' for k, _ in SCENARIOS.get(user.role, [])):
        pending = rows(con.execute("""SELECT i.id, i.date, b.name AS bull FROM insemination i JOIN bull b ON b.id = i.bull_id
            WHERE i.animal_id = ? AND i.date < ? AND NOT EXISTS
              (SELECT 1 FROM pregnancy_check c WHERE c.insemination_id = i.id)
            ORDER BY i.date DESC LIMIT 5""", (animal_id, _today())))
        out['pending_inseminations'] = pending
    if detailed:
        out['cases'] = cases
    for key, label in SCENARIOS.get(user.role, []):
        why = None
        if key in FEMALE_ONLY and p['sex'] != 'F':
            why = 'только для самок'
        elif key == 'recovery' and not cases:
            why = 'нет незакрытых лечений'
        elif key == 'pregnancy_check' and not pending:
            why = 'нет осеменений без результата'
        elif key == 'milk_test' and p['last_calving'] is None:
            why = 'нет отёла'
        out['scenarios'].append({'key': key, 'title': label, 'enabled': why is None, 'why': why})
    return out


def _summary(kind, data, con):
    parts = {
        'health': lambda: f"{data.get('diagnosis')}, {data.get('drug')}",
        'recovery': lambda: f"выздоровление {data.get('date')}",
        'vet_procedure': lambda: f"{data.get('type')}",
        'insemination': lambda: 'осеменение ' + str(data.get('date')),
        'pregnancy_check': lambda: 'УЗИ: ' + {'PREGNANT': 'стельная', 'OPEN': 'яловая'}.get(data.get('result'), ''),
        'movement': lambda: f"перевод в «{data.get('to_group') or 'прежнюю группу'}»",
        'calving': lambda: 'отёл ' + str(data.get('date')),
        'milk_test': lambda: f"удой {data.get('milk_kg')} кг",
    }
    return parts[kind]()[:200]


def _entry(con, row, user):
    """Состояние быстрой записи по журналу: действует, исправлена или отменена."""
    entity = {'health': 'treatment', 'recovery': 'health_case', 'vet_procedure': 'vet_procedure'}.get(
        row['record_type'], row['record_type'])
    later = [r[0] for r in con.execute(
        """SELECT action FROM audit_log WHERE entity = ? AND entity_id = ? AND id > ?
           AND channel IN ('ui','reversal','rollback') ORDER BY id""", (entity, row['record_id'], row['audit_id']))]
    if row['record_type'] == 'recovery':
        open_again = con.execute('SELECT recovered_on FROM health_case WHERE id = ?', (row['record_id'],)).fetchone()
        cancelled = open_again is None or open_again[0] is None
    else:
        cancelled = any(a in ('cancel', 'rollback_delete') for a in later)
    state = 'отменена' if cancelled else 'исправлена' if 'update' in later else 'действует'
    return {'id': row['id'], 'animal_id': row['animal_id'], 'inv': row['inv'], 'name': row['name'],
            'scenario': row['scenario'], 'title': TITLES.get(row['scenario'], row['scenario']),
            'record': {'type': row['record_type'], 'id': row['record_id']}, 'summary': row['summary'],
            'created_at': row['created_at'], 'author': row['author'], 'state': state,
            'mine': row['user_id'] == user.id}


ENTRY_SQL = """SELECT f.*, p.inv, p.name, coalesce(u.full_name, u.login) AS author FROM fast_entry f
    JOIN app_user u ON u.id = f.user_id LEFT JOIN v_passport p ON p.animal_id = f.animal_id"""


def recent(con, user, limit=20):
    """Свои быстрые записи; руководитель видит все."""
    where, args = ('1', []) if user.can('audit.all') else ('f.user_id = ?', [user.id])
    found = con.execute(f'{ENTRY_SQL} WHERE {where} ORDER BY f.id DESC LIMIT ?',
                        [*args, max(1, min(int(limit), 100))]).fetchall()
    return {'items': [_entry(con, r, user) for r in found]}


def _saved(con, user, request_id):
    row = con.execute(f'{ENTRY_SQL} WHERE f.user_id = ? AND f.request_id = ?', (user.id, request_id)).fetchone()
    return row and _entry(con, row, user)


def save(con, user, data):
    """data: scenario, animal_id, expected_inv, request_id, data{…поля события}."""
    kind = data.get('scenario')
    if not isinstance(kind, str) or kind not in TITLES:
        raise NotFound('Неизвестный сценарий')
    if kind not in {k for k, _ in SCENARIOS.get(user.role, [])}:
        raise Forbidden('Этот сценарий недоступен вашей роли')
    animal_id = as_id(data.get('animal_id'), 'животное')
    request_id = data.get('request_id')
    if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9-]{8,64}', request_id):
        raise Invalid('Нет идентификатора отправки: обновите страницу')
    fields = data.get('data')
    if not isinstance(fields, dict):
        raise Invalid('Нет данных формы')
    # повторная отправка той же формы (плохая связь, двойное нажатие) не создаёт дубль
    done = _saved(con, user, request_id)
    if done:
        if (done['animal_id'], done['scenario']) != (animal_id, kind):
            raise Blocked('Эта форма уже отправлена для другой записи: начните заново')
        return {'entry': done, 'repeated': True, 'card': card(con, user, animal_id)}
    current = card(con, user, animal_id)
    if str(data.get('expected_inv')) != str(current['inv']):
        raise Blocked('Номер животного не совпадает с подтверждённым: выберите животное заново')
    fields = {**fields, 'comment': 'Быстрое внесение'}

    def remember(record_type, record_id):
        if _saved(con, user, request_id):
            raise Blocked('Эта форма уже отправлена')
        audit_id = con.execute('SELECT max(id) FROM audit_log').fetchone()[0]
        con.execute("""INSERT INTO fast_entry (user_id, request_id, animal_id, scenario, record_type, record_id,
            audit_id, summary) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (user.id, request_id, animal_id, kind, record_type, record_id, audit_id,
                     _summary(kind, fields, con)))

    events.add_event(con, user, animal_id, kind, fields, after=remember)
    return {'entry': _saved(con, user, request_id), 'repeated': False, 'card': card(con, user, animal_id)}
