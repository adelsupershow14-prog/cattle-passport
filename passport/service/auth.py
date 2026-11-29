"""Пароли (scrypt), сессии и защита от перебора.

В базе хранятся только хэши паролей и хэши токенов сессий.
"""
import base64
import datetime as dt
import hashlib
import hmac
import json
import secrets
from pathlib import Path

from .. import db
from .core import Forbidden, Invalid, ServiceError, Unauthorized, require_text, transaction, user_from_row

N, R, P = 2 ** 14, 8, 1
MIN_PASSWORD, MAX_PASSWORD = 8, 128
SESSION_HOURS, IDLE_MINUTES = 12, 120
MAX_FAILURES, LOCK_MINUTES = 5, 15
DEMO_FILE = Path(__file__).resolve().parent.parent / 'demo_accounts.json'


class TooManyAttempts(ServiceError):
    status = 429


def _now():
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _stamp(moment):
    return moment.strftime('%Y-%m-%d %H:%M:%S')


def _scrypt(password, salt, n=N, r=R, p=P):
    return hashlib.scrypt(password.encode('utf-8'), salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=32)


def check_password_rules(password):
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise Invalid(f'Пароль: от {MIN_PASSWORD} до {MAX_PASSWORD} символов')
    return password


def hash_password(password):
    salt = secrets.token_bytes(16)
    parts = ['scrypt', N, R, P, base64.b64encode(salt).decode(),
             base64.b64encode(_scrypt(check_password_rules(password), salt)).decode()]
    return '$'.join(map(str, parts))


def verify_password(password, stored):
    try:
        _, n, r, p, salt, digest = stored.split('$')
        got = _scrypt(password, base64.b64decode(salt), int(n), int(r), int(p))
        return hmac.compare_digest(got, base64.b64decode(digest))
    except (ValueError, AttributeError):
        return False


# чтобы ответ для несуществующего логина занимал столько же времени
_DUMMY = hash_password(secrets.token_urlsafe(16))


def log(con, login, event, user_id=None, by=None, details=None):
    con.execute('INSERT INTO auth_event (login, user_id, event, by_user_id, details) VALUES (?, ?, ?, ?, ?)',
                (login, user_id, event, by, details and json.dumps(details, ensure_ascii=False)))


def _failures(con, login):
    """Неудачные попытки за окно блокировки после последнего успеха или сброса пароля."""
    return con.execute("""SELECT count(*) FROM auth_event WHERE login = ? AND event = 'login_failed'
        AND occurred_at > datetime('now', ?) AND id > coalesce((SELECT max(id) FROM auth_event
            WHERE login = ? AND event IN ('login', 'password_reset')), 0)""",
                       (login, f'-{LOCK_MINUTES} minutes', login)).fetchone()[0]


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def login(con, name, password, demo=False):
    """-> (токен, пользователь). Токен показывается только здесь."""
    name = str(name or '').strip().lower()[:64]
    if not isinstance(password, str):
        password = ''
    if _failures(con, name) >= MAX_FAILURES:
        raise TooManyAttempts(f'Слишком много неудачных попыток. Повторите через {LOCK_MINUTES} минут.')
    row = con.execute('SELECT * FROM app_user WHERE login = ?', (name,)).fetchone()
    usable = bool(row and row['password_hash'] and row['is_active'] and (demo or not row['is_demo']))
    correct = verify_password(password[:MAX_PASSWORD], row['password_hash'] if usable else _DUMMY)
    if not (usable and correct):
        with transaction(con):
            log(con, name, 'login_failed', row and row['id'])
        raise Unauthorized('Неверный логин или пароль')
    token = secrets.token_urlsafe(32)
    now = _now()
    with transaction(con):
        con.execute("""INSERT INTO session (token_hash, user_id, created_at, expires_at, last_seen)
            VALUES (?, ?, ?, ?, ?)""", (_digest(token), row['id'], _stamp(now),
                                        _stamp(now + dt.timedelta(hours=SESSION_HOURS)), _stamp(now)))
        log(con, name, 'login', row['id'])
    return token, user_from_row(con, row)


def authenticate(con, token, demo=False):
    """Пользователь по токену сессии или 401."""
    if not token:
        raise Unauthorized('Требуется вход')
    row = con.execute("""SELECT u.*, s.id AS session_id, s.expires_at, s.last_seen FROM session s
        JOIN app_user u ON u.id = s.user_id WHERE s.token_hash = ? AND s.revoked_at IS NULL""",
                      (_digest(token),)).fetchone()
    now = _now()
    if (row is None or not row['is_active'] or (row['is_demo'] and not demo) or row['expires_at'] <= _stamp(now)
            or row['last_seen'] <= _stamp(now - dt.timedelta(minutes=IDLE_MINUTES))):
        raise Unauthorized('Сессия недействительна или истекла: войдите снова')
    if row['last_seen'] <= _stamp(now - dt.timedelta(minutes=1)):  # не писать на каждый запрос
        try:
            con.execute('UPDATE session SET last_seen = ? WHERE id = ?', (_stamp(now), row['session_id']))
        except db.sqlite3.OperationalError:
            pass  # база занята импортом: отметка обновится позже
    return user_from_row(con, row)


def logout(con, token):
    row = con.execute("""SELECT s.id, u.id AS user_id, u.login FROM session s JOIN app_user u ON u.id = s.user_id
        WHERE s.token_hash = ? AND s.revoked_at IS NULL""", (_digest(token or ''),)).fetchone()
    if row:
        with transaction(con):
            con.execute('UPDATE session SET revoked_at = ? WHERE id = ?', (_stamp(_now()), row['id']))
            log(con, row['login'], 'logout', row['user_id'])


def revoke_sessions(con, user_id, keep_token=None):
    con.execute('UPDATE session SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL AND token_hash <> ?',
                (_stamp(_now()), user_id, _digest(keep_token or '')))


def change_own_password(con, user, token, data):
    old, new = data.get('old_password'), data.get('new_password')
    row = con.execute('SELECT * FROM app_user WHERE id = ?', (user.id,)).fetchone()
    if row['is_demo']:
        raise Forbidden('Пароль демо-аккаунта не меняется')
    if _failures(con, user.login) >= MAX_FAILURES:
        raise TooManyAttempts(f'Слишком много неудачных попыток. Повторите через {LOCK_MINUTES} минут.')
    require_text(old, 'текущий пароль', MAX_PASSWORD)
    if not verify_password(str(old), row['password_hash']):
        with transaction(con):
            log(con, user.login, 'login_failed', user.id)
        raise Invalid('Текущий пароль указан неверно')
    hashed = hash_password(new)
    with transaction(con):
        con.execute('UPDATE app_user SET password_hash = ? WHERE id = ?', (hashed, user.id))
        revoke_sessions(con, user.id, keep_token=token)
        log(con, user.login, 'password_changed', user.id, by=user.id)
    return {'ok': True}


# ---------- демо-аккаунты ----------

def demo_accounts():
    return json.loads(DEMO_FILE.read_text(encoding='utf-8'))


def seed_demo(con):
    """Создать демо-аккаунты из demo_accounts.json. Настоящие учётные записи не трогаются."""
    for account in demo_accounts():
        row = con.execute('SELECT * FROM app_user WHERE login = ?', (account['login'],)).fetchone()
        if row and row['password_hash'] and not row['is_demo']:
            continue
        with transaction(con):
            uid = db.ensure_user(con, account['login'], account['role'])
            if not (row and row['password_hash'] and verify_password(account['password'], row['password_hash'])):
                con.execute("""UPDATE app_user SET full_name = ?, password_hash = ?, role = ?, is_demo = 1,
                    created_at = coalesce(created_at, datetime('now')) WHERE id = ?""",
                            (account['full_name'], hash_password(account['password']), account['role'], uid))
                if row is None or not row['password_hash']:  # участок задаётся только при создании
                    con.execute('DELETE FROM user_group WHERE user_id = ?', (uid,))
                    con.executemany('INSERT INTO user_group VALUES (?, ?)',
                                    [(uid, g) for g in account.get('groups', [])])
