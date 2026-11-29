"""Партии импорта: загрузка с предпросмотром, учёт и откат."""
import hashlib
import io
import json
import sqlite3
import zipfile
from collections import Counter

from .. import db, flags, importer, xlsx
from .core import Blocked, Invalid, NotFound, require_text, rows, transaction

MAX_UPLOAD = 25 * 1024 * 1024
MAX_UNPACKED = 300 * 1024 * 1024


def upload(con, user, content, file_name, commit):
    user.require('import.run')
    if not content or len(content) > MAX_UPLOAD:
        raise Invalid('Файл пуст или больше 25 МБ')
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise Invalid('Файл слишком велик после распаковки')
        book = xlsx.read(io.BytesIO(content))
        importer.check_book(book)
    except importer.BookError as e:
        raise Invalid(str(e))
    except Invalid:
        raise
    except Exception as e:  # повреждённый или чужой файл
        raise Invalid(f'Не удалось прочитать книгу Excel ({type(e).__name__})')
    sha = hashlib.sha256(content).hexdigest()
    same = con.execute("SELECT id FROM import_batch WHERE sha256 = ? AND status = 'committed'", (sha,)).fetchone()
    before = Counter(r[0] for r in con.execute("SELECT rule FROM dq_issue WHERE status <> 'resolved'"))
    report = importer.run_import(con, book, file_name[:200], sha, login=user.login, commit=commit)
    report['already_loaded_batch'] = same[0] if same else None
    report['flag_changes'] = {r: report['flags'].get(r, 0) - before.get(r, 0)
                              for r in flags.RULES if report['flags'].get(r, 0) != before.get(r, 0)}
    report['quarantine_total'] = len(report['quarantine'])
    report['quarantine'] = report['quarantine'][:200]
    if not commit:
        report['batch'] = None
    return report


def listing(con, user):
    user.require('import.view')
    batches = rows(con.execute("""SELECT b.*, u.login, r.login AS rolled_back_login FROM import_batch b
        JOIN app_user u ON u.id = b.user_id LEFT JOIN app_user r ON r.id = b.rolled_back_by ORDER BY b.id DESC"""))
    for b in batches:
        sheets, total = {}, Counter()
        for r in con.execute('SELECT sheet, status, count(*) FROM import_row WHERE batch_id = ? GROUP BY 1, 2', (b['id'],)):
            sheets.setdefault(r[0], {})[r[1]] = r[2]
            total[r[1]] += r[2]
        b.update(sheets=sheets, total={'rows': sum(total.values()), **total})
    return {'items': batches}


def errors(con, user, batch_id):
    user.require('import.view')
    return rows(con.execute("""SELECT sheet, row_no, status, message FROM import_row
        WHERE batch_id = ? AND status IN ('quarantine','conflict') ORDER BY sheet, row_no""", (batch_id,)))


def _blockers(con, batch_id):
    """Что мешает откату: всё, что делали с записями партии после неё."""
    found = []
    later = con.execute("""SELECT l.entity, l.channel, l.import_batch_id, count(DISTINCT l.entity_id) AS n
        FROM audit_log l
        JOIN (SELECT entity, entity_id, min(id) AS first FROM audit_log
              WHERE import_batch_id = ? AND channel = 'import' GROUP BY 1, 2) t
          ON t.entity = l.entity AND t.entity_id = l.entity_id AND l.id > t.first
        LEFT JOIN import_batch b ON b.id = l.import_batch_id
        WHERE l.channel IN ('ui','api','import','reversal') AND l.import_batch_id IS NOT ?
          AND coalesce(b.status, '') <> 'rolled_back'
        GROUP BY 1, 2, 3""", (batch_id, batch_id)).fetchall()
    for r in later:
        who = f"загрузка № {r['import_batch_id']}" if r['channel'] == 'import' else 'ручная правка'
        found.append(f"{r['entity']}: {r['n']} записей изменены позже ({who})")
    linked = con.execute("""SELECT l.entity, count(*) FROM audit_log l WHERE l.channel IN ('ui','api')
        AND json_extract(l.new_values, '$.import_row_id') IN (SELECT id FROM import_row WHERE batch_id = ?)
        AND l.action = 'insert' GROUP BY 1""", (batch_id,)).fetchall()
    for r in linked:
        found.append(f'{r[0]}: {r[1]} записей созданы разбором карантина этой загрузки')
    cancelled = con.execute("""SELECT count(*) FROM reversal WHERE animal_id IN
        (SELECT animal_id FROM audit_log WHERE import_batch_id = ? AND channel = 'import')""", (batch_id,)).fetchone()[0]
    if cancelled:
        found.append(f'{cancelled} отмен записей по этим животным: откат вернул бы или исказил отменённое')
    waived = con.execute("""SELECT count(*) FROM dq_issue WHERE status = 'waived' AND animal_id IN
        (SELECT animal_id FROM audit_log WHERE import_batch_id = ? AND channel = 'import')""", (batch_id,)).fetchone()[0]
    if waived:
        found.append(f'{waived} флагов по этим животным сняты вручную: сначала верните их')
    return found


def _undo(con, batch_id):
    """Обратить изменения партии в обратном порядке по журналу."""
    done = {}
    entries = con.execute("""SELECT * FROM audit_log WHERE import_batch_id = ? AND channel = 'import'
        ORDER BY id DESC""", (batch_id,)).fetchall()
    for e in entries:
        table = e['entity']
        if table not in db.AUDITED:
            raise Blocked(f'Неизвестная таблица в журнале: {table}')
        count = done.setdefault(table, {'deleted': 0, 'restored': 0})
        if e['action'] == 'insert':
            if table == 'bull':
                con.execute('DELETE FROM bull_alias WHERE bull_id = ?', (e['entity_id'],))
            if table == 'animal':
                con.execute('DELETE FROM dq_issue WHERE animal_id = ?', (e['entity_id'],))
            count['deleted'] += con.execute(f'DELETE FROM {table} WHERE id = ?', (e['entity_id'],)).rowcount
        else:
            old, new = json.loads(e['old_values']), json.loads(e['new_values'])
            changed = {k: v for k, v in old.items() if new.get(k) != v}
            if changed:
                sets = ', '.join(f'{k} = ?' for k in changed)
                count['restored'] += con.execute(f'UPDATE {table} SET {sets} WHERE id = ?',
                                                 [*changed.values(), e['entity_id']]).rowcount
    return done


def rollback(con, user, batch_id, data):
    """data: reason, dry_run. С dry_run только показывает, что будет удалено и восстановлено."""
    user.require('import.rollback')
    dry_run = bool(data.get('dry_run', True))
    reason = (str(data.get('reason') or '').strip() or 'предпросмотр отката') if dry_run \
        else require_text(data.get('reason'), 'причину отката')
    try:
        with transaction(con, commit=not dry_run):
            batch = con.execute('SELECT * FROM import_batch WHERE id = ?', (batch_id,)).fetchone()
            if batch is None:
                raise NotFound('Загрузка не найдена')
            if batch['status'] != 'committed':
                raise Blocked('Эта загрузка уже откатана')
            blockers = _blockers(con, batch_id)
            if blockers:
                raise Blocked('Откат невозможен: поверх этой загрузки есть более поздние изменения', blockers)
            with db.acting(con, user.id, 'rollback', reason=reason, batch_id=batch_id):
                changes = _undo(con, batch_id)
            con.execute("""UPDATE import_batch SET status = 'rolled_back', rolled_back_at = datetime('now'),
                rolled_back_by = ?, rollback_reason = ? WHERE id = ?""", (user.id, reason, batch_id))
            flags.refresh(con)
    except sqlite3.IntegrityError:
        raise Blocked('Откат невозможен: на записи этой загрузки ссылаются более поздние записи',
                      ['Сначала откатите более поздние загрузки или разберите ручные записи'])
    return {'batch': batch_id, 'dry_run': dry_run, 'changes': changes}
