"""Флаги неполной истории и противоречий (раздел 3 ARCHITECTURE.md).

Просрочки считаются от даты актуальности соответствующего журнала, а не от сегодня
(или от даты из настройки as_of_date). Пороги берутся из настроек.
"""
import bisect
import datetime as dt
from collections import Counter, defaultdict

from . import settings

RULES = {
    'ID-01': ('gap', 'нет ИНЖ'),
    'ID-02': ('conflict', 'ИНЖ повторяется у нескольких карточек'),
    'ID-03': ('conflict', 'один инв. № у нескольких животных в стаде'),
    'ID-04': ('gap', 'карточка восстановлена из событий'),
    'ID-05': ('conflict', 'строка файла не привязана к животному или не загружена'),
    'ID-06': ('conflict', 'ИНЖ и инв. № в событии не совпадают'),
    'PD-01': ('gap', 'не указана мать или отец'),
    'PD-02': ('info', 'покупное животное без родословной'),
    'PD-03': ('conflict', 'карточка расходится с журналом отёлов или осеменений'),
    'RP-01': ('gap', 'нет результата УЗИ дольше порога'),
    'RP-02': ('conflict', 'срок отёла прошёл, а отёла, прерывания и выбытия нет'),
    'RP-03': ('conflict', 'отёл без осеменения в журнале'),
    'RP-04': ('info', 'осеменение до поступления в хозяйство (внешняя история)'),
    'CL-01': ('conflict', 'нарушена нумерация лактаций'),
    'CL-02': ('gap', 'живой телёнок без номера'),
    'CL-03': ('info', 'нет веса телёнка'),
    'ML-01': ('gap', 'дойная корова без контрольной дойки дольше порога'),
    'ML-02': ('gap', 'пропущенные контрольные дойки в лактации'),
    'ML-03': ('gap', 'нет жира, белка или соматических клеток'),
    'ML-04': ('conflict', 'подозрительное значение удоя'),
    'ML-05': ('conflict', 'контрольная дойка в сухостое'),
    'VT-01': ('critical', 'положительный результат исследования, животное в стаде'),
    'VT-02': ('gap', 'результат исследования не определён'),
    'VT-03': ('critical', 'действует ожидание по молоку'),
    'VT-04': ('gap', 'просрочено плановое ветмероприятие'),
    'MV-01': ('conflict', 'разрыв цепочки перемещений'),
    'MV-02': ('conflict', 'группа в реестре не совпадает с перемещениями'),
    'MV-03': ('gap', 'в стаде, но нет перемещений'),
    'ST-01': ('conflict', 'статус «выбыл», а акта выбытия нет'),
    'ST-02': ('conflict', 'событие после выбытия или до рождения'),
}
LIVE = "a.record_state IN ('active','stub') AND a.voided_at IS NULL"
HERD = LIVE + ' AND NOT EXISTS (SELECT 1 FROM disposal d WHERE d.animal_id = a.id AND d.voided_at IS NULL)'
OWN = 'собственного воспроизводства'


def days(a, b):
    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def reference_dates(con, cfg):
    """Дата актуальности каждого журнала и даты общих контрольных доек."""
    counts = con.execute('SELECT test_date, count(*) AS n FROM milk_test GROUP BY test_date ORDER BY test_date').fetchall()
    threshold = min(cfg['milk_session_min_tests'], max((r['n'] for r in counts), default=0))
    sessions = [r['test_date'] for r in counts if r['n'] >= threshold]
    out = {}
    for table in ('insemination', 'calving', 'health_case', 'vet_procedure'):
        # единичные ручные записи не сдвигают дату отсчёта для всего стада
        out[table] = (con.execute(f"SELECT max(date) FROM {table} WHERE source = 'import'").fetchone()[0]
                      or con.execute(f'SELECT max(date) FROM {table}').fetchone()[0])
    out['milk_test'] = sessions[-1] if sessions else None
    if cfg['as_of_date']:
        out = {t: cfg['as_of_date'] for t in out}
    return out, sessions


def collect(con):
    """-> ({(правило, ссылка): (animal_id, сообщение)}, {ключ: уровень, если отличается от обычного})"""
    found, levels = {}, {}
    cfg = settings.load(con)

    def add(rule, ref, animal, extra=''):
        title = RULES[rule][1]
        found[rule, str(ref)] = (animal, f'{title}: {extra}' if extra else title)

    def sql(rule, query, *args):
        """Запрос возвращает (ссылка, animal_id, пояснение)."""
        for ref, animal, extra in con.execute(query, args):
            add(rule, ref, animal, extra or '')

    def grouped(query):
        out = defaultdict(list)
        for r in con.execute(query):
            out[r['animal_id']].append(r)
        return out

    as_of, all_tests = reference_dates(con, cfg)
    # последняя загрузка каждой строки среди неоткатанных партий
    latest_rows = """(SELECT r.*, max(r.id) FROM import_row r JOIN import_batch b ON b.id = r.batch_id
        WHERE b.status = 'committed' AND r.warnings LIKE ? GROUP BY r.sheet, r.row_hash)"""

    sql('ID-01', f'SELECT a.id, a.id, NULL FROM animal a WHERE a.inj IS NULL AND {LIVE}')
    sql('ID-02', """SELECT a.id, a.id, a.inj FROM animal a WHERE a.record_state <> 'merged' AND a.inj IN
        (SELECT inj FROM animal WHERE record_state <> 'merged' AND inj IS NOT NULL GROUP BY inj HAVING count(*) > 1)
        AND a.record_state = 'suspect_duplicate'""")
    sql('ID-02', f"""SELECT sheet || ':' || substr(row_hash, 1, 12), animal_id, 'полный повтор строки ' || row_no
        FROM {latest_rows}""", '%duplicate_card%')
    sql('ID-03', f"""WITH h AS (SELECT a.id, i.value FROM animal a JOIN animal_identifier i ON i.animal_id = a.id AND i.kind = 'INV'
        WHERE {HERD}) SELECT id, id, '№ ' || value FROM h WHERE value IN (SELECT value FROM h GROUP BY value HAVING count(*) > 1)""")
    sql('ID-04', "SELECT id, id, NULL FROM animal WHERE record_state = 'stub' AND voided_at IS NULL")
    sql('ID-05', """SELECT sheet || ':' || substr(row_hash, 1, 12), animal_id,
        sheet || ', строка ' || row_no || ' — ' || coalesce(message, status) FROM v_quarantine""")
    sql('ID-06', f"""SELECT sheet || ':' || substr(row_hash, 1, 12), animal_id, sheet || ', строка ' || row_no
        FROM {latest_rows}""", '%inj_inv_mismatch%')

    sql('PD-01', f"""SELECT a.id, a.id, NULL FROM animal a WHERE {LIVE} AND a.record_state = 'active' AND a.origin = ?
        AND (a.dam_id IS NULL OR a.sire_bull_id IS NULL)""", OWN)
    sql('PD-02', f"""SELECT a.id, a.id, a.origin FROM animal a WHERE {LIVE} AND a.origin <> ?
        AND a.dam_id IS NULL AND a.sire_bull_id IS NULL""", OWN)
    sql('PD-03', """SELECT cc.id, a.id, trim(CASE WHEN a.dam_id <> c.dam_id THEN 'мать ' ELSE '' END ||
          CASE WHEN a.sex <> cc.sex THEN 'пол ' ELSE '' END || CASE WHEN a.birth_date <> c.date THEN 'дата рождения' ELSE '' END)
        FROM calving_calf cc JOIN calving c ON c.id = cc.calving_id JOIN animal a ON a.id = cc.calf_animal_id
        WHERE a.dam_id <> c.dam_id OR a.sex <> cc.sex OR a.birth_date <> c.date""")

    ins = grouped("""SELECT i.id, i.animal_id, i.date, i.bull_id, p.result FROM insemination i
        LEFT JOIN pregnancy_check p ON p.insemination_id = i.id ORDER BY i.date""")
    calv = grouped('SELECT id, dam_id AS animal_id, date, lactation_no FROM calving ORDER BY date')
    gone = dict(con.execute('SELECT animal_id, date FROM disposal WHERE voided_at IS NULL'))
    aborts = grouped("""SELECT h.animal_id, h.date FROM health_case h JOIN ref_item r ON r.id = h.diagnosis_id
        WHERE r.name = 'Прерывание стельности'""")
    animals = {r['id']: r for r in con.execute('SELECT * FROM animal')}

    for r in con.execute("""SELECT cc.calf_animal_id AS calf, c.date, c.dam_id, a.sire_bull_id FROM calving_calf cc
            JOIN calving c ON c.id = cc.calving_id JOIN animal a ON a.id = cc.calf_animal_id
            WHERE a.sire_bull_id IS NOT NULL"""):
        sires = {i['bull_id'] for i in ins.get(r['dam_id'], [])
                 if i['result'] == 'PREGNANT' and 250 <= days(i['date'], r['date']) <= 300}
        if sires and r['sire_bull_id'] not in sires:
            add('PD-03', f"sire:{r['calf']}", r['calf'], 'отец')

    if as_of['insemination']:
        sql('RP-01', """SELECT i.id, i.animal_id, i.date FROM insemination i
            WHERE NOT EXISTS (SELECT 1 FROM pregnancy_check p WHERE p.insemination_id = i.id)
              AND julianday(?) - julianday(i.date) > ?""", as_of['insemination'], cfg['uzi_overdue_days'])
    for animal, items in ins.items():
        for i in items:
            start = i['date']
            limit = cfg['gestation_overdue_days']
            if i['result'] != 'PREGNANT' or not as_of['calving'] or days(start, as_of['calving']) <= limit:
                continue
            closed = (any(250 <= days(start, c['date']) <= 300 for c in calv.get(animal, []))
                      or (animal in gone and days(start, gone[animal]) <= limit)
                      or any(0 < days(start, a['date']) <= limit for a in aborts.get(animal, [])))
            if not closed:
                add('RP-02', i['id'], animal, f'осеменение {start}')

    for animal, items in calv.items():
        previous = None
        for c in items:
            date, number = c['date'], c['lactation_no']
            if not any(250 <= days(i['date'], date) <= 300 for i in ins.get(animal, [])):
                imported = animals[animal]['origin'] != OWN
                earlier = any(i['date'] < date for i in ins.get(animal, []))
                # у покупного без более ранних записей это объяснимое отсутствие, не конфликт
                add('RP-04' if imported and not earlier else 'RP-03', c['id'], animal, f'отёл {date}')
            expected = 1 if previous is None else previous + 1
            if number is None or number != expected:
                add('CL-01', c['id'], animal, f'отёл {date}: № {number}, ожидался {expected}')
            previous = number if number is not None else expected

    sql('CL-02', """SELECT cc.id, c.dam_id, c.date FROM calving_calf cc JOIN calving c ON c.id = cc.calving_id
        WHERE cc.alive = 1 AND cc.calf_animal_id IS NULL""")
    sql('CL-03', """SELECT cc.id, c.dam_id, c.date FROM calving_calf cc JOIN calving c ON c.id = cc.calving_id
        WHERE cc.weight_kg IS NULL""")

    moves = grouped("""SELECT m.*, f.name AS src, t.name AS dst FROM movement m
        LEFT JOIN ref_item f ON f.id = m.from_group_id LEFT JOIN ref_item t ON t.id = m.to_group_id
        WHERE m.voided_at IS NULL ORDER BY m.date, m.id""")
    dry = {a: [m['date'] for m in ms if m['dst'] == 'Сухостой'] for a, ms in moves.items()}
    tests = grouped('SELECT id, animal_id, test_date, milk_kg FROM milk_test ORDER BY test_date')

    for animal, items in calv.items():
        have = {t['test_date'] for t in tests.get(animal, [])}
        for k, c in enumerate(items):
            start = c['date']
            ends = [items[k + 1]['date']] if k + 1 < len(items) else []
            ends += [d for d in dry.get(animal, []) if d > start][:1]
            if animal in gone:
                ends.append(gone[animal])
            end = min(ends, default='9999-12-31')
            window = all_tests[bisect.bisect_left(all_tests, start):bisect.bisect_left(all_tests, end)]
            missed = [d for d in window if 5 <= days(start, d) <= 290 and d not in have]
            if missed:
                add('ML-02', c['id'], animal, ', '.join(missed))
        last, now = items[-1]['date'], as_of['milk_test']
        if now and animal not in gone and 5 <= days(last, now) <= 400 and not any(d > last for d in dry.get(animal, [])):
            recent = [d for d in have if d >= last]
            if days(max(recent, default=last), now) > cfg['milk_gap_days']:
                add('ML-01', animal, animal, f'на {now}')

    sql('ML-03', """SELECT id, animal_id, test_date FROM milk_test
        WHERE fat_pct IS NULL OR protein_pct IS NULL OR scc IS NULL""")
    sql('ML-04', """SELECT id, animal_id, test_date || ': ' || milk_raw FROM milk_test
        WHERE milk_kg IS NULL AND milk_raw IS NOT NULL""")
    overdue_vaccinations(con, cfg, as_of['vet_procedure'], gone, add, levels)
    for animal, items in tests.items():
        for t in items:
            before = [m for m in moves.get(animal, []) if m['date'] < t['test_date'] and m['kind'] in ('entry', 'transfer')]
            if before and before[-1]['dst'] == 'Сухостой':
                add('ML-05', t['id'], animal, t['test_date'])

    sql('VT-01', f"""SELECT v.id, a.id, v.type || ', ' || v.date FROM vet_procedure v JOIN animal a ON a.id = v.animal_id
        WHERE v.result = 'POS' AND {HERD}""")
    sql('VT-02', "SELECT id, animal_id, type || ', ' || date FROM vet_procedure WHERE result = 'UNKNOWN'")
    if as_of['health_case']:
        # открытые случаи из файла считаются на дату журнала; введённые в системе и закрытые — на сегодня
        today = cfg['as_of_date'] or dt.date.today().isoformat()
        sql('VT-03', f"""SELECT t.id, a.id, 'до ' || t.milk_hold_until || ' (на ' || ? || ')' FROM treatment t
            JOIN health_case h ON h.id = t.case_id JOIN animal a ON a.id = h.animal_id
            WHERE t.milk_hold_until >= ? AND (t.milk_hold_until >= ?
                  OR (h.recovered_on IS NULL AND t.source = 'import')) AND {HERD}""",
            as_of['health_case'], as_of['health_case'], today)

    for animal, items in moves.items():
        chain = [m for m in items if m['kind'] in ('entry', 'transfer')]  # госпиталь — временный
        for p, c in zip(chain, chain[1:]):
            if c['src'] and p['dst'] and c['src'] != p['dst']:
                add('MV-01', c['id'], animal, f"{c['date']}: был в «{p['dst']}», переведён из «{c['src']}»")
    sql('MV-02', f"""SELECT a.id, a.id, 'реестр: ' || r.name || ', по перемещениям: ' || coalesce(c.name, '—')
        FROM animal a JOIN ref_item r ON r.id = a.src_group_id JOIN v_current_group g ON g.animal_id = a.id
        LEFT JOIN ref_item c ON c.id = g.group_id
        WHERE {HERD} AND a.src_group_id IS NOT g.group_id
          AND EXISTS (SELECT 1 FROM movement m WHERE m.animal_id = a.id)
          -- после перемещения, внесённого в системе, выгрузка Реестра устарела
          AND (SELECT m.source FROM movement m WHERE m.animal_id = a.id
               ORDER BY m.date DESC, m.id DESC LIMIT 1) <> 'manual'""")
    sql('MV-03', f'SELECT a.id, a.id, NULL FROM animal a WHERE {HERD} AND NOT EXISTS (SELECT 1 FROM movement m WHERE m.animal_id = a.id)')

    sql('ST-01', f"SELECT a.id, a.id, a.src_status FROM animal a WHERE {HERD.replace(LIVE, '1')} AND a.src_status <> 'в стаде' AND a.record_state <> 'merged'")
    sql('ST-02', """WITH e AS (
          SELECT 'ins' AS t, id, animal_id, date FROM insemination UNION ALL SELECT 'calv', id, dam_id, date FROM calving
          UNION ALL SELECT 'milk', id, animal_id, test_date FROM milk_test UNION ALL SELECT 'case', id, animal_id, date FROM health_case
          UNION ALL SELECT 'vet', id, animal_id, date FROM vet_procedure UNION ALL SELECT 'move', id, animal_id, date FROM movement)
        SELECT e.t || ':' || e.id, a.id, e.date FROM e JOIN animal a ON a.id = e.animal_id
        LEFT JOIN disposal d ON d.animal_id = a.id AND d.voided_at IS NULL
        WHERE e.date < a.birth_date OR e.date > d.date""")

    return found, levels


def overdue_vaccinations(con, cfg, now, gone, add, levels):
    """VT-04. Пока интервал не подтверждён ветслужбой, это справочный флаг."""
    plan = settings.vaccination_plan(con)
    if not now or not plan:
        return
    last = {(r[0], r[1]): r[2] for r in con.execute(
        'SELECT animal_id, type, max(date) FROM vet_procedure GROUP BY animal_id, type')}
    herd = con.execute(f'SELECT a.id, a.birth_date FROM animal a WHERE {HERD}').fetchall()
    for kind, interval, confirmed in plan:
        for animal, birth in herd:
            if days(birth, now) < cfg['vacc_min_age_days']:
                continue
            since = last.get((animal, kind))
            start = since or (dt.date.fromisoformat(birth) + dt.timedelta(days=cfg['vacc_min_age_days'])).isoformat()
            if days(start, now) > interval + cfg['vacc_grace_days']:
                ref = f'{animal}:{kind}'
                note = '' if confirmed else ' (интервал не подтверждён ветслужбой)'
                add('VT-04', ref, animal, f"{kind}, последнее: {since or 'нет'}, на {now}{note}")
                if not confirmed:
                    levels['VT-04', ref] = 'info'


def refresh(con):
    """Пересчитать флаги: новые открыть, исчезнувшие закрыть, снятые вручную не трогать."""
    found, levels = collect(con)
    con.executemany("""INSERT INTO dq_issue (rule, ref, animal_id, message, severity) VALUES (?, ?, ?, ?, ?)
        ON CONFLICT (rule, ref) DO UPDATE SET animal_id = excluded.animal_id, message = excluded.message,
          severity = excluded.severity,
          status = CASE dq_issue.status WHEN 'waived' THEN 'waived' ELSE 'open' END""",
                    [(r, ref, a, m, levels.get((r, ref), RULES[r][0])) for (r, ref), (a, m) in found.items()])
    stale = [(r['id'],) for r in con.execute("SELECT id, rule, ref FROM dq_issue WHERE status = 'open'")
             if (r['rule'], r['ref']) not in found]
    con.executemany("UPDATE dq_issue SET status = 'resolved' WHERE id = ?", stale)
    return Counter(rule for rule, _ in found)
