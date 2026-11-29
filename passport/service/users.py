"""Управление учётными записями и активность сотрудников (руководитель)."""
import re

from .. import db, normalize as n
from . import auth
from .core import ROLES, Forbidden, Invalid, NotFound, require_text, rows, transaction

LOGIN = re.compile(r'[a-z][a-z0-9._-]{2,31}')


def _public(con, row):
    """Только безопасные поля: хэш пароля не покидает сервер."""
    return {'id': row['id'], 'login': row['login'], 'full_name': row['full_name'] or row['login'],
            'role': row['role'], 'role_title': ROLES.get(row['role'], row['role']),
            'is_active': bool(row['is_active']), 'is_demo': bool(row['is_demo']),
            'has_password': bool(row['password_hash']),
            'groups': [r[0] for r in con.execute(
                'SELECT group_name FROM user_group WHERE user_id = ? ORDER BY group_name', (row['id'],))]}


DEMO_READONLY = ('Демо-аккаунт только просматривает пользователей: его пароль общеизвестен. '
                 'Учётные записи заводит настоящий руководитель или команда «python -m passport user».')


def _is_demo(con, user):
    row = con.execute('SELECT is_demo FROM app_user WHERE id = ?', (user.id,)).fetchone()
    return bool(row and row[0])


def _require_real(con, user):
    """Иначе любой, кто видит пароли демо-ролей, завёл бы себе постоянную учётную запись."""
    user.require('users.manage')
    if _is_demo(con, user):
        raise Forbidden(DEMO_READONLY)


def listing(con, user):
    user.require('users.manage')
    found = con.execute(f"SELECT * FROM app_user WHERE role IN ({', '.join('?' * len(ROLES))}) ORDER BY login",
                        list(ROLES)).fetchall()
    return {'items': [_public(con, r) for r in found], 'groups': list(dict.fromkeys(n.GROUPS.values())),
            'readonly': DEMO_READONLY if _is_demo(con, user) else None}


def _role(value):
    if not isinstance(value, str) or value not in ROLES:
        raise Invalid('Выберите роль')
    return value


def _groups(value):
    allowed = set(n.GROUPS.values())
    if not isinstance(value, list) or any(not isinstance(g, str) or g not in allowed for g in value):
        raise Invalid('Неизвестный участок (группа)')
    return sorted(set(value))


def _set_groups(con, user_id, groups):
    con.execute('DELETE FROM user_group WHERE user_id = ?', (user_id,))
    con.executemany('INSERT INTO user_group VALUES (?, ?)', [(user_id, g) for g in groups])


def create(con, user, data):
    _require_real(con, user)
    login = str(data.get('login') or '').strip().lower()
    if not LOGIN.fullmatch(login):
        raise Invalid('Логин: 3–32 символа, латинские буквы, цифры, точка, дефис; начинается с буквы')
    full_name = require_text(data.get('full_name'), 'ФИО', 120)
    role, groups = _role(data.get('role')), _groups(data.get('groups') or [])
    hashed = auth.hash_password(data.get('password'))
    with transaction(con):
        if con.execute('SELECT 1 FROM app_user WHERE login = ?', (login,)).fetchone():
            raise Invalid('Такой логин уже есть')
        uid = db.insert(con, 'app_user', {'login': login, 'role': role, 'full_name': full_name,
                                          'password_hash': hashed})
        con.execute("UPDATE app_user SET created_at = datetime('now') WHERE id = ?", (uid,))
        _set_groups(con, uid, groups)
        auth.log(con, login, 'user_created', uid, by=user.id,
                 details={'full_name': full_name, 'role': role, 'groups': groups})
    return {'ok': True, 'id': uid}


def update(con, user, user_id, data):
    """full_name, role, groups, is_active, password (сброс). Изменение прав завершает сессии."""
    _require_real(con, user)
    reason = require_text(data.get('reason'), 'причину изменения')
    with transaction(con):
        row = con.execute('SELECT * FROM app_user WHERE id = ?', (user_id,)).fetchone()
        if row is None or row['role'] not in ROLES:
            raise NotFound('Пользователь не найден')
        before = _public(con, row)
        changes = {}
        if 'full_name' in data:
            changes['full_name'] = require_text(data['full_name'], 'ФИО', 120)
        if 'role' in data:
            changes['role'] = _role(data['role'])
        if 'is_active' in data:
            if not isinstance(data['is_active'], bool):
                raise Invalid('Статус: активен или отключён')
            changes['is_active'] = int(data['is_active'])
        changes = {k: v for k, v in changes.items() if row[k] != v}
        groups = _groups(data['groups']) if 'groups' in data else None
        password = data.get('password') or None
        if user_id == user.id and ({'role', 'is_active'} & set(changes)):
            raise Invalid('Нельзя менять собственную роль или отключать себя')
        if row['is_demo'] and (password or 'role' in changes):
            raise Invalid('У демо-аккаунта нельзя менять пароль и роль')
        if password:
            changes['password_hash'] = auth.hash_password(password)
        for key, value in changes.items():
            con.execute(f'UPDATE app_user SET {key} = ? WHERE id = ?', (value, user_id))  # ключи из списка выше
        if groups is not None:
            _set_groups(con, user_id, groups)
        after = _public(con, con.execute('SELECT * FROM app_user WHERE id = ?', (user_id,)).fetchone())
        diff = {k: [before[k], after[k]] for k in after if before[k] != after[k]}
        if not diff and not password:
            raise Invalid('Нет изменений')
        if password or {'role', 'is_active', 'groups'} & set(diff):
            auth.revoke_sessions(con, user_id)
        auth.log(con, row['login'], 'password_reset' if password else 'user_updated', user_id, by=user.id,
                 details={'changes': diff, 'reason': reason})
    return {'ok': True}


def activity(con, user, days=30):
    user.require('users.manage')
    since = f'-{max(1, min(int(days), 3650))} days'
    staff = rows(con.execute("""SELECT u.login, coalesce(u.full_name, u.login) AS full_name, u.role,
          sum(a.action = 'insert') AS created, sum(a.action = 'update') AS updated,
          sum(a.action = 'cancel') AS cancelled, max(a.occurred_at) AS last_change,
          (SELECT max(occurred_at) FROM auth_event e WHERE e.user_id = u.id AND e.event = 'login') AS last_login
        FROM app_user u LEFT JOIN audit_log a ON a.user_id = u.id AND a.channel IN ('ui','reversal')
          AND a.occurred_at > datetime('now', ?)
        WHERE u.role <> 'admin' GROUP BY u.id ORDER BY u.login""", (since,)))
    events = rows(con.execute("""SELECT e.occurred_at, e.login, e.event, b.login AS by_login, e.details
        FROM auth_event e LEFT JOIN app_user b ON b.id = e.by_user_id ORDER BY e.id DESC LIMIT 100"""))
    return {'staff': staff, 'events': events}
