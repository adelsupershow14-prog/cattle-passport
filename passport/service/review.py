"""Разбор карантина, спорных карточек и флагов. Каждое решение — запись в журнале."""
import json
import re

from .. import db, importer, normalize as n
from . import access
from .core import Forbidden, Invalid, NotFound, as_id, require_text, rows, writing

VET_SHEETS = set(access.VET_SHEETS)
LINKABLE = {'Осеменения': 'insemination', 'Контрольные дойки': 'milk', 'Ветжурнал': 'health',
            'Ветмероприятия': 'procedure', 'Перемещения': 'movement'}
FEMALE_ONLY = {'Осеменения', 'Контрольные дойки'}
DATE_KEY = {'Контрольные дойки': 'Test date'}
CARD_EVENTS = [('insemination', 'animal_id'), ('calving', 'dam_id'), ('calving_calf', 'calf_animal_id'),
               ('milk_test', 'animal_id'), ('health_case', 'animal_id'), ('vet_procedure', 'animal_id'),
               ('movement', 'animal_id'), ('disposal', 'animal_id'), ('animal', 'dam_id')]


def _decision(con, kind, key, since=''):
    r = con.execute("""SELECT d.action, d.comment, d.created_at, coalesce(u.full_name, u.login) AS login
        FROM decision d JOIN app_user u ON u.id = d.user_id
        WHERE d.target_type = ? AND d.target_key = ? AND d.created_at >= ? ORDER BY d.id DESC LIMIT 1""",
                    (kind, key, since)).fetchone()
    return dict(r) if r else None


def _record(con, user, kind, key, action, comment, animal_id=None, ref=None):
    db.insert(con, 'decision', dict(target_type=kind, target_key=key, action=action, comment=comment,
                                    animal_id=animal_id, animal_ref=ref and json.dumps(ref), user_id=user.id))


# ---------- карантин ----------

def _date(sheet, raw):
    try:
        return n.date(raw.get(DATE_KEY.get(sheet, 'Дата')))
    except n.Bad:
        return None


def candidates(con, sheet, raw):
    """Кому может принадлежать строка. Только подсказка: выбирает специалист."""
    date = _date(sheet, raw)
    who = str(raw.get('Животное') or raw.get('Инв. №') or raw.get('Animal ID') or '').strip()
    where, args = None, []
    if who:
        m = re.match(r'\d+', who)
        if m:
            where = "EXISTS (SELECT 1 FROM animal_identifier i WHERE i.animal_id = p.animal_id AND i.kind = 'INV' AND i.value = ?)"
            args = [m.group()]
        else:
            where, args = 'norm(p.name) = norm(?)', [who]
    elif raw.get('ИНЖ'):
        where, args = 'p.inj = ?', [re.sub(r'\s', '', str(raw['ИНЖ'])).upper()]
    if where is None:
        return []
    if date:
        where += ' AND p.birth_date <= ? AND (p.disposal_date IS NULL OR p.disposal_date >= ?)'
        args += [date, date]
    return rows(con.execute(f"""SELECT p.animal_id, p.inv, p.inj, p.name, p.birth_date, p.current_group, p.lactation_no
        FROM v_passport p WHERE {where} AND p.record_state <> 'suspect_duplicate'
        ORDER BY CAST(p.inv AS INTEGER) LIMIT 20""", args))


def _require_sheet(user, sheet):
    if not access.sheet_visible(user, sheet):
        raise Forbidden(f'Строки листа «{sheet}» разбирает другая роль')


def quarantine(con, user, sheet='', state='', limit=50, offset=0):
    user.require('review.quarantine')
    if sheet:
        _require_sheet(user, sheet)
    items = []
    for r in con.execute('SELECT * FROM v_quarantine WHERE ? = \'\' OR sheet = ? ORDER BY sheet, row_no', (sheet, sheet)):
        if not access.sheet_visible(user, r['sheet']):
            continue
        decision = _decision(con, 'quarantine', f"{r['sheet']}:{r['row_hash']}")
        current = decision['action'] if decision else 'new'
        if state and state != current:
            continue
        items.append({'row_id': r['id'], 'batch_id': r['batch_id'], 'sheet': r['sheet'], 'row_no': r['row_no'],
                      'status': r['status'], 'message': r['message'], 'raw': json.loads(r['raw']),
                      'decision': decision, 'state': current, 'linkable': r['sheet'] in LINKABLE})
    page = items[max(0, int(offset)):][:max(1, min(int(limit), 200))]
    for item in page:
        item['candidates'] = candidates(con, item['sheet'], item['raw'])
    return {'total': len(items), 'items': page}


def decide_quarantine(con, user, row_id, data):
    action = data.get('action')
    comment = require_text(data.get('comment'))
    if action not in ('link', 'clarify', 'defer'):
        raise Invalid('Неизвестное решение')
    with writing(con, user, comment):
        r = con.execute('SELECT * FROM v_quarantine WHERE id = ?', (row_id,)).fetchone()
        if r is None:
            raise NotFound('Строка уже разобрана или не найдена')
        sheet, key = r['sheet'], f"{r['sheet']}:{r['row_hash']}"
        _require_sheet(user, sheet)
        if action != 'link':
            user.require('review.comment')
            _record(con, user, 'quarantine', key, action, comment)
        else:
            user.require('review.link_vet' if sheet in VET_SHEETS else 'review.link')
            if sheet not in LINKABLE:
                raise Invalid(f'Строки листа «{sheet}» нельзя привязать вручную: исправьте файл и загрузите снова')
            raw = json.loads(r['raw'])
            a = con.execute("""SELECT a.*, d.date AS gone FROM animal a LEFT JOIN disposal d ON d.animal_id = a.id
                WHERE a.id = ? AND a.record_state IN ('active','stub')""",
                            (as_id(data.get('animal_id'), 'животное'),)).fetchone()
            if a is None:
                raise Invalid('Выберите животное с подтверждённой карточкой')
            date = _date(sheet, raw)
            if date is None:
                raise Invalid('В строке нет читаемой даты: привязка невозможна')
            if date < a['birth_date'] or (a['gone'] and date > a['gone']):
                raise Invalid('Дата строки вне периода жизни этого животного в хозяйстве')
            if sheet in FEMALE_ONLY and a['sex'] != 'F':
                raise Invalid('Это событие возможно только для самки')
            inv = con.execute("SELECT value FROM animal_identifier WHERE animal_id = ? AND kind = 'INV' ORDER BY id DESC",
                              (a['id'],)).fetchone()
            ref = {'inj': a['inj'], 'inv': inv and inv[0], 'birth_date': a['birth_date']}
            _record(con, user, 'quarantine', key, 'link', comment, a['id'], ref)
            row = importer.Row(sheet, r['row_no'], raw, r['id'], r['row_hash'])
            worker = importer.Importer(con, {}, source='manual')
            worker.each(sheet, getattr(worker, LINKABLE[sheet]), rows=[row])
            if row.status in ('quarantine', 'conflict'):
                raise Invalid(f'Строку не удалось загрузить: {row.message or "противоречит ручной записи"}')
    return {'ok': True}


# ---------- флаги ----------

def issues(con, user, rule='', status='open', severity='', limit=50, offset=0):
    user.require('review.issues')
    if rule:
        access.require_rule(user, rule)
    visible = sorted(access.rules(user))
    where, args = ['d.status = ?', f'd.rule IN ({access.marks(visible)})'], [status, *visible]
    for column, value in (('d.rule', rule), ('d.severity', severity)):
        if value:
            where.append(f'{column} = ?')
            args.append(value)
    condition = ' AND '.join(where)
    total = con.execute(f'SELECT count(*) FROM dq_issue d WHERE {condition}', args).fetchone()[0]
    items = rows(con.execute(f"""SELECT d.*, p.inv, p.inj, p.name, p.status AS animal_status FROM dq_issue d
        LEFT JOIN v_passport p ON p.animal_id = d.animal_id WHERE {condition}
        ORDER BY p.status <> 'в стаде', d.rule, CAST(p.inv AS INTEGER), d.id LIMIT ? OFFSET ?""",
                             [*args, max(1, min(int(limit), 200)), max(0, int(offset))]))
    for item in items:
        item['decision'] = _decision(con, 'issue', f"{item['rule']}:{item['ref']}", item['first_seen'])
    return {'total': total, 'items': access.redact_issues(user, items)}


def decide_issue(con, user, issue_id, data):
    action = data.get('action')
    comment = require_text(data.get('comment'))
    if action not in ('clarify', 'defer', 'waive', 'reopen'):
        raise Invalid('Неизвестное решение')
    with writing(con, user, comment):
        issue = con.execute('SELECT * FROM dq_issue WHERE id = ?', (issue_id,)).fetchone()
        if issue is None or issue['status'] == 'resolved':
            raise NotFound('Флаг не найден или уже закрыт')
        user.require('review.issues')
        access.require_rule(user, issue['rule'])
        if action in ('waive', 'reopen'):
            user.require('review.waive_vet' if issue['rule'].startswith('VT-') else 'review.waive')
            waived = action == 'waive'
            con.execute('UPDATE dq_issue SET status = ?, resolution = ?, resolved_by = ? WHERE id = ?',
                        ('waived' if waived else 'open', comment if waived else None,
                         user.id if waived else None, issue_id))
        else:
            user.require('review.comment')
        _record(con, user, 'issue', f"{issue['rule']}:{issue['ref']}", action, comment, issue['animal_id'])
    return {'ok': True}


# ---------- спорные карточки ----------

def _linked(con, animal_id):
    counts = {}
    for table, column in CARD_EVENTS:
        count = con.execute(f'SELECT count(*) FROM {table} WHERE {column} = ?', (animal_id,)).fetchone()[0]
        if count:
            counts[table] = counts.get(table, 0) + count
    return counts


def _card(con, animal_id):
    r = dict(con.execute('SELECT * FROM v_passport WHERE animal_id = ?', (animal_id,)).fetchone())
    r['linked'] = _linked(con, animal_id)
    r['note'] = con.execute('SELECT note FROM animal WHERE id = ?', (animal_id,)).fetchone()[0]
    return r


def duplicates(con, user):
    user.require('review.cards')
    items = []
    for r in con.execute("""SELECT id, inj FROM animal WHERE record_state = 'suspect_duplicate' ORDER BY id""").fetchall():
        card = _card(con, r['id'])
        others = [x[0] for x in con.execute("""SELECT id FROM animal WHERE inj = ? AND id <> ?
            AND record_state IN ('active','stub')""", (r['inj'], r['id']))]
        items.append({'suspect': card, 'originals': [_card(con, i) for i in others],
                      'decision': _decision(con, 'card', f"{card['inj']}:{card['inv']}")})
    exact = rows(con.execute("""SELECT r.row_no, r.animal_id, r.message FROM import_row r
        JOIN import_batch b ON b.id = r.batch_id AND b.status = 'committed'
        WHERE r.warnings LIKE '%duplicate_card%' GROUP BY r.row_hash ORDER BY r.row_no"""))
    return {'items': items, 'exact': exact}


def decide_card(con, user, animal_id, data):
    action = data.get('action')
    comment = require_text(data.get('comment'))
    if action not in ('merge', 'clarify', 'defer'):
        raise Invalid('Неизвестное решение')
    with writing(con, user, comment):
        card = con.execute("""SELECT * FROM v_passport WHERE animal_id = ? AND record_state = 'suspect_duplicate'""",
                           (animal_id,)).fetchone()
        if card is None:
            raise NotFound('Спорная карточка не найдена')
        user.require('review.cards')
        key = f"{card['inj']}:{card['inv']}"
        if action != 'merge':
            user.require('review.comment')
        else:
            user.require('review.merge')
            main = con.execute("""SELECT * FROM animal WHERE id = ? AND inj = ? AND record_state IN ('active','stub')""",
                               (as_id(data.get('into_id'), 'основную карточку'), card['inj'])).fetchone()
            if main is None:
                raise Invalid('Объединить можно только с основной карточкой того же ИНЖ')
            linked = _linked(con, animal_id)
            if linked:
                raise Invalid('К карточке привязаны события (' + ', '.join(f'{k}: {v}' for k, v in linked.items())
                              + '). Объединение отменено: пометьте «уточнить»')
            db.update(con, 'animal', animal_id, {'record_state': 'merged', 'merged_into_id': main['id']})
        _record(con, user, 'card', key, action, comment, animal_id)
    return {'ok': True}
