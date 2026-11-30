"""Чтение: дашборд, поиск, паспорт, история изменений, справочники.

Каждый запрос ограничен ролью пользователя (access.py).
"""
import datetime as dt
import json
import re

from .. import flags, normalize as n, settings
from . import access, records
from .core import Forbidden, NotFound, rows

HERD = "p.status = 'в стаде' AND p.record_state <> 'suspect_duplicate'"
PROBLEMS = ['MV-01', 'MV-02', 'ML-02', 'ML-01', 'CL-01', 'RP-01', 'VT-04', 'VT-02']
# служебные поля, которые в журнале дублируют колонки «кто», «когда» и ссылку на объект
HIDDEN_FIELDS = {'id', 'version', 'import_row_id', 'user_id', 'created_at', 'animal_ref', 'target_type', 'target_key',
                 'case_id', 'calving_id', 'insemination_id'}


def one(con, sql, *args):
    return con.execute(sql, args).fetchone()


def _completeness_allowed(user):
    return 'completeness' in access.sections(user)


def dashboard(con, user):
    scope, args = access.scope(user)
    herd_where = f'{HERD} AND {scope}'
    herd = one(con, f'SELECT count(*) FROM v_passport p WHERE {herd_where}', *args)[0]
    groups = rows(con.execute(f"""SELECT coalesce(current_group, 'группа не определена') AS name, count(*) AS count
        FROM v_passport p WHERE {herd_where} GROUP BY 1 ORDER BY count DESC""", args))
    visible = sorted(access.rules(user))
    open_flags = f"""FROM dq_issue q JOIN v_passport p ON p.animal_id = q.animal_id
        WHERE q.status = 'open' AND {herd_where} AND q.rule IN ({access.marks(visible)})"""
    critical = rows(con.execute(f"""SELECT q.id AS issue_id, q.rule, q.message, p.animal_id, p.inv, p.inj, p.name,
        p.current_group {open_flags} AND q.severity = 'critical' ORDER BY q.rule, p.inv""", [*args, *visible]))
    access.redact_issues(user, critical)
    counts = {r[0]: r[1] for r in con.execute(
        f'SELECT q.rule, count(DISTINCT q.animal_id) {open_flags} GROUP BY q.rule', [*args, *visible])}
    as_of, _ = flags.reference_dates(con, settings.load(con))
    out = {
        'herd': herd, 'groups': groups, 'critical': critical, 'as_of': as_of,
        'problems': [{'rule': r, 'title': flags.RULES[r][1], 'animals': counts.get(r, 0)}
                     for r in PROBLEMS if r in access.rules(user)],
    }
    if _completeness_allowed(user):
        out['completeness'] = {r[0]: r[1] for r in con.execute(
            f'SELECT completeness, count(*) FROM v_passport p WHERE {herd_where} GROUP BY 1', args)}
    if 'disposal' in access.sections(user):
        out['statuses'] = rows(con.execute(f"""SELECT CASE WHEN status = 'в стаде' THEN 'в стаде' ELSE disposal_type END
            AS name, count(*) AS count FROM v_passport p WHERE record_state <> 'suspect_duplicate' AND {scope}
            GROUP BY 1 ORDER BY count DESC""", args))
    if user.can('review.quarantine'):
        out['quarantine'] = sum(1 for r in con.execute('SELECT sheet FROM v_quarantine')
                                if access.sheet_visible(user, r[0]))
    if user.can('review.cards'):
        out['suspect_cards'] = one(con, "SELECT count(*) FROM animal WHERE record_state = 'suspect_duplicate'")[0]
    if user.can('settings.view'):
        out['unconfirmed_settings'] = sum(1 for s in settings.describe(con) if s['confirm'] and not s['confirmed'])
    return out


def _redact(user, row):
    """Убрать из строки паспорта поля закрытых разделов."""
    row = dict(row)
    allowed = access.sections(user)
    if 'completeness' not in allowed:
        row['completeness'] = None
    if 'pedigree' not in allowed:
        row['dam_id'] = row['sire_code'] = row['sire_name'] = None
    if 'disposal' not in allowed:
        row['disposal_type'] = None
    return row


def search(con, user, q='', completeness='', group='', rule='', status='', limit=50, offset=0):
    scope, args = access.scope(user)
    where, args = [scope], list(args)
    q = (q or '').strip()[:100]
    if q:
        compact = re.sub(r'\s', '', q).upper().translate(str.maketrans('КТ', 'KT'))
        if q.isdigit() and len(q) <= 6:
            where.append("""EXISTS (SELECT 1 FROM animal_identifier i WHERE i.animal_id = p.animal_id
                AND i.kind = 'INV' AND i.value LIKE ?)""")
            args.append(q + '%')
        elif re.fullmatch(r'(KZ)?T?\d{6,}', compact) or compact.startswith('KZT'):
            where.append('p.inj LIKE ?')
            args.append(f'%{compact}%')
        else:
            where.append('instr(norm(p.name), norm(?)) > 0')
            args.append(q)
    if completeness:
        if not _completeness_allowed(user):
            raise Forbidden('Полнота паспортов недоступна вашей роли')
        where.append('p.completeness = ?')
        args.append(completeness)
    if group:
        where.append('p.current_group = ?')
        args.append(group)
    if rule:
        access.require_rule(user, rule)
        where.append("""EXISTS (SELECT 1 FROM dq_issue d WHERE d.animal_id = p.animal_id
            AND d.rule = ? AND d.status = 'open')""")
        args.append(rule)
    if status == 'herd':
        where.append(HERD)
    elif status == 'gone':
        where.append("p.status = 'выбыло'")
    condition = ' AND '.join(where)
    total = one(con, f'SELECT count(*) FROM v_passport p WHERE {condition}', *args)[0]
    exact = q if q.isdigit() else ''
    found = con.execute(f"""SELECT p.* FROM v_passport p WHERE {condition}
        ORDER BY p.inv = ? DESC, p.status <> 'в стаде', CAST(p.inv AS INTEGER), p.animal_id LIMIT ? OFFSET ?""",
                        [*args, exact, max(1, min(int(limit), 200)), max(0, min(int(offset), 10 ** 9))])
    return {'total': total, 'items': [_redact(user, r) for r in found]}


def brief(con, animal_id):
    if animal_id is None:
        return None
    r = one(con, 'SELECT animal_id, inv, inj, name, birth_date FROM v_passport WHERE animal_id = ?', animal_id)
    return dict(r) if r else None


def passport(con, user, animal_id):
    head = one(con, 'SELECT * FROM v_passport WHERE animal_id = ?', animal_id)
    if head is None:
        merged = one(con, 'SELECT merged_into_id FROM animal WHERE id = ?', animal_id)
        if merged and merged[0]:
            return passport(con, user, merged[0])
        raise NotFound('Животное не найдено')
    access.require_animal(con, user, animal_id)
    allowed = access.sections(user)
    zone = access.in_zone(con, user, animal_id)  # вне участка оператор видит только свои записи
    head = _redact(user, head)
    card = one(con, 'SELECT * FROM animal WHERE id = ?', animal_id)
    head.update(foreign_no=card['foreign_no'], arrival_date=card['arrival_date'], note=card['note'],
                source=card['source'])
    authors, edited = records.provenance(con, animal_id)

    def own(table, row_id):
        a = authors.get((table, row_id))
        return a is not None and a['user_id'] == user.id

    def mark(items, kind, table, id_key='id'):
        """Кто внёс запись и что с ней можно сделать этому пользователю."""
        out = []
        for item in items:
            rid = item[id_key]
            if rid is None or not (zone or own(table, rid)):
                continue
            row = one(con, f'SELECT * FROM {table} WHERE id = ?', rid)
            author = authors.get((table, rid))
            can_edit, can_cancel, _ = records.rights(con, user, kind, row, author)
            item.update(record_id=rid, author=author and author['name'], edited=(table, rid) in edited,
                        can_edit=can_edit, can_cancel=can_cancel)
            out.append(item)
        return out

    def q(section, sql):
        return rows(con.execute(sql, (animal_id,))) if section in allowed else []

    def recoveries(items):
        for item in items:
            if item['recovered_on']:
                case = one(con, 'SELECT * FROM health_case WHERE id = ?', item['case_id'])
                can_edit, can_cancel, _ = records.rights(con, user, 'recovery', case, None)
                item['recovery'] = {'record_id': case['id'], 'can_edit': can_edit, 'can_cancel': can_cancel}
        return items

    inseminations = mark(q('repro', """SELECT i.id, i.date, b.code AS bull_code, b.name AS bull_name, i.sexed,
        i.technician, i.heat_method, i.source FROM insemination i JOIN bull b ON b.id = i.bull_id
        WHERE i.animal_id = ? ORDER BY i.date DESC"""), 'insemination', 'insemination')
    for i in inseminations:
        i['checks'] = mark(rows(con.execute('SELECT id, date, result, source FROM pregnancy_check '
                                            'WHERE insemination_id = ? ORDER BY date', (i['id'],))),
                           'pregnancy_check', 'pregnancy_check')
    calvings = mark(q('calving', 'SELECT * FROM calving WHERE dam_id = ? ORDER BY date DESC'), 'calving', 'calving')
    for c in calvings:
        c['calves'] = mark(rows(con.execute("""SELECT cc.*, a.inj AS calf_inj FROM calving_calf cc
            LEFT JOIN animal a ON a.id = cc.calf_animal_id WHERE cc.calving_id = ? ORDER BY cc.seq""", (c['id'],))),
                           'calf', 'calving_calf') if zone else []
    lactations = q('milk', 'SELECT * FROM v_lactation WHERE animal_id = ? ORDER BY start_date DESC')
    for lac in lactations:
        lac['milk'] = mark(rows(con.execute("""SELECT id, test_date, milk_kg, milk_raw, fat_pct, protein_pct, scc,
            CAST(julianday(test_date) - julianday(?) AS INTEGER) AS dim, source
            FROM milk_test WHERE calving_id = ? ORDER BY test_date""", (lac['start_date'], lac['calving_id']))),
                           'milk_test', 'milk_test')
    loose = mark(q('milk', """SELECT id, test_date, milk_kg, milk_raw, fat_pct, protein_pct, scc, NULL AS dim, source
        FROM milk_test WHERE animal_id = ? AND calving_id IS NULL ORDER BY test_date"""), 'milk_test', 'milk_test')
    if loose:
        lactations.append({'lactation_no': None, 'start_date': None, 'milk': loose})
    if not zone:
        lactations = [lac for lac in lactations if lac['milk']]
        for lac in lactations:
            lac.update(tests=len(lac['milk']), avg_milk_kg=None, dry_off_date=None)

    visible_rules = sorted(access.rules(user))
    issues = rows(con.execute(f"""SELECT d.id, d.rule, d.severity, d.message, d.status, d.resolution,
          (SELECT x.action || ': ' || x.comment FROM decision x WHERE x.target_type = 'issue'
             AND x.target_key = d.rule || ':' || d.ref AND x.created_at >= d.first_seen
             ORDER BY x.id DESC LIMIT 1) AS decision
        FROM dq_issue d WHERE d.animal_id = ? AND d.status <> 'resolved' AND d.rule IN ({access.marks(visible_rules)})
        ORDER BY d.severity <> 'critical', d.severity <> 'conflict', d.severity <> 'gap', d.rule, d.id""",
                              (animal_id, *visible_rules)))
    if not zone:
        issues = [i for i in issues if i['severity'] == 'critical']
    access.redact_issues(user, issues)

    timeline = []
    if zone:
        names = [name for name, section in access.EVENT_SECTION.items() if section in allowed]
        names += access.COMMON_EVENTS
        timeline = rows(con.execute(f"""SELECT date, event, details FROM v_timeline WHERE animal_id = ?
            AND event IN ({access.marks(names)}) ORDER BY date DESC, event = 'Рождение'""", (animal_id, *names)))
    pedigree = 'pedigree' in allowed
    return {
        'animal': head, 'in_zone': zone, 'sections': sorted(allowed),
        'identifiers': rows(con.execute('SELECT kind, value, valid_from, valid_to FROM animal_identifier '
                                        'WHERE animal_id = ? ORDER BY kind, id', (animal_id,))),
        'dam': brief(con, head['dam_id']),
        'offspring': rows(con.execute("""SELECT animal_id, inv, inj, name, sex, birth_date, status FROM v_passport
            WHERE dam_id = ? ORDER BY birth_date""", (animal_id,))) if pedigree else [],
        'issues': issues,
        'inseminations': inseminations,
        'calvings': calvings,
        'lactations': lactations,
        'health': recoveries(mark(q('health', """SELECT t.id, h.id AS case_id, h.recovered_on, t.comment, h.date, h.raw_text, r.name AS diagnosis, h.udder_quarter, t.drug,
              t.dose_text, t.route, t.course_days, t.milk_hold_days, t.milk_hold_until, t.vet, t.source
            FROM health_case h JOIN ref_item r ON r.id = h.diagnosis_id JOIN treatment t ON t.case_id = h.id
            WHERE h.animal_id = ? ORDER BY h.date DESC, t.id"""), 'health', 'treatment')),
        'procedures': mark(q('health', """SELECT id, date, type, product, series, result, result_raw, source
            FROM vet_procedure WHERE animal_id = ? ORDER BY date DESC, type"""), 'vet_procedure', 'vet_procedure'),
        'movements': mark(q('movement', """SELECT m.id, m.date, f.name AS from_group, t.name AS to_group, m.reason,
              m.kind, m.source FROM movement m LEFT JOIN ref_item f ON f.id = m.from_group_id
            LEFT JOIN ref_item t ON t.id = m.to_group_id WHERE m.animal_id = ? ORDER BY m.date DESC, m.id DESC"""),
                          'movement', 'movement'),
        'disposal': mark(q('disposal', """SELECT id, date, type, reason, live_weight_kg, act_no, source
            FROM disposal WHERE animal_id = ?"""), 'disposal', 'disposal'),
        'timeline': timeline,
    }


# ---------- журнал изменений ----------

def _labels(con):
    refs = {r['id']: r['name'] for r in con.execute('SELECT id, name FROM ref_item')}
    bulls = {r['id']: f"{r['code']} {r['name']}" for r in con.execute('SELECT id, code, name FROM bull')}
    return {'from_group_id': refs, 'to_group_id': refs, 'src_group_id': refs, 'breed_id': refs,
            'diagnosis_id': refs, 'bull_id': bulls, 'sire_bull_id': bulls}


def _audit(con, where, args, limit, offset):
    sql = f"""FROM audit_log l JOIN app_user u ON u.id = l.user_id
        LEFT JOIN import_batch b ON b.id = l.import_batch_id WHERE {where}"""
    total = one(con, f'SELECT count(*) {sql}', *args)[0]
    labels = _labels(con)
    items = []
    for r in con.execute(f"""SELECT l.*, u.login, b.status AS batch_status {sql}
            ORDER BY l.id DESC LIMIT ? OFFSET ?""",
                         [*args, max(1, min(int(limit), 200)), max(0, min(int(offset), 10 ** 9))]):
        old = json.loads(r['old_values']) if r['old_values'] else {}
        new = json.loads(r['new_values']) if r['new_values'] else {}
        changes = []
        for key in sorted(set(old) | set(new)):
            a, b = old.get(key), new.get(key)
            if key in HIDDEN_FIELDS or a == b:
                continue
            show = lambda v: labels.get(key, {}).get(v, v)
            changes.append({'field': key, 'old': show(a), 'new': show(b)})
        items.append({**{k: r[k] for k in ('id', 'occurred_at', 'user_id', 'user_name', 'login', 'role', 'entity',
                                           'entity_id', 'animal_id', 'action', 'reason', 'channel',
                                           'import_batch_id', 'batch_status')},
                      'changes': changes})
    return {'total': total, 'items': items}


# «своё» — то, что человек внёс сам; загрузка файла не открывает чужие разделы
OWN = "(l.user_id = ? AND l.channel <> 'import')"


def history(con, user, animal_id, include_import=False, limit=100, offset=0):
    """История правок животного. Записи откатанных загрузок не показываются: id могли быть выданы заново."""
    access.require_animal(con, user, animal_id)
    allowed = sorted(access.entities(user))
    where = f"""l.animal_id = ? AND coalesce(b.status, '') <> 'rolled_back'
        AND ({OWN} OR l.entity IN ({access.marks(allowed)}))"""
    args = [animal_id, user.id, *allowed]
    if not access.in_zone(con, user, animal_id):
        where += ' AND l.user_id = ?'
        args.append(user.id)
    if not include_import:
        where += " AND l.channel <> 'import'"
    return _audit(con, where, args, limit, offset)


def audit(con, user, channel='', entity='', author='', limit=100, offset=0):
    """Общий журнал: руководитель видит всё, остальные — свои разделы и свои записи."""
    where, args = ['1'], []
    if not user.can('audit.all'):
        allowed = [] if user.role == 'operator' else sorted(access.entities(user) - {'animal', 'animal_identifier'})
        where.append(f'({OWN} OR l.entity IN ({access.marks(allowed)}))')
        args += [user.id, *allowed]
    if author == 'me':
        where.append('l.user_id = ?')
        args.append(user.id)
    elif author:
        where.append('u.login = ?')
        args.append(author)
    if channel:
        where.append('l.channel = ?')
        args.append(channel)
    else:
        where.append("l.channel <> 'import'")
    if entity:
        where.append('l.entity = ?')
        args.append(entity)
    private = [k for k, d in settings.DEFAULTS.items() if d.get('private') and not user.can(f"settings.{d['owner']}")]
    if private:  # деньги не видны в журнале тем, кому не видны в настройках
        where.append(f"""NOT (l.entity = 'setting' AND coalesce(
            (SELECT key FROM setting s WHERE s.id = l.entity_id), '') IN ({access.marks(private)}))""")
        args += private
    return _audit(con, ' AND '.join(where), args, limit, offset)


def refs(con, user):
    column = lambda sql: [r[0] for r in con.execute(sql)]
    allowed = access.sections(user)
    return {
        'groups': list(dict.fromkeys(n.GROUPS.values())),
        'breeds': list(dict.fromkeys(n.BREEDS.values())),
        'diagnoses': list(dict.fromkeys(n.DIAGNOSES.values())) if 'health' in allowed else [],
        'procedure_types': sorted({*column('SELECT DISTINCT type FROM vet_procedure'),
                                   *[k for k, *_ in settings.vaccination_plan(con)]}) if 'health' in allowed else [],
        'disposal_types': column('SELECT DISTINCT type FROM disposal ORDER BY type') if 'disposal' in allowed else [],
        'bulls': rows(con.execute('SELECT id, code, name FROM bull ORDER BY name')) if 'repro' in allowed else [],
        'rules': [{'rule': k, 'severity': s, 'title': t} for k, (s, t) in flags.RULES.items()
                  if k in access.rules(user)],
        'today': dt.date.today().isoformat(),
    }
