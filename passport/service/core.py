"""Пользователи, права ролей и общая транзакция записи."""
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass

from .. import db, flags
from .. import normalize as n

ROLES = {'zootech': 'Зоотехник', 'vet': 'Ветврач', 'operator': 'Оператор', 'manager': 'Руководитель'}
DEMO_USERS = {'zoo': 'zootech', 'vet': 'vet', 'oper': 'operator', 'boss': 'manager'}

# действие -> роли, которым оно разрешено. Что именно видно в разрешённом разделе — в access.py.
PERMISSIONS = {
    'event.insemination': {'zootech', 'operator'},
    'event.pregnancy_check': {'zootech', 'operator'},
    'event.calving': {'zootech', 'operator'},
    'event.milk_test': {'zootech', 'operator'},
    'event.health': {'vet'},
    'event.vet_procedure': {'vet'},
    'event.movement': {'zootech', 'operator', 'vet'},  # ветврач — только госпиталь
    'event.disposal': {'zootech', 'vet'},
    'record.cancel_any': {'manager'},  # контроль: отменить любую запись
    'animal.edit': {'zootech'},
    # выписка включает и ветданные, и происхождение: выдают те, кто отвечает за такой документ
    'passport.issue': {'vet', 'manager'},
    'review.quarantine': {'zootech', 'vet', 'manager'},  # смотреть (ветврач — только ветлисты)
    'review.cards': {'zootech', 'manager'},
    'review.issues': {'zootech', 'vet', 'manager'},
    'review.comment': {'zootech', 'vet'},   # «уточнить» и «отложить»
    'review.link': {'zootech'},             # привязка строк карантина зоотехнических листов
    'review.link_vet': {'vet'},             # привязка строк ветеринарных листов
    'review.waive': {'zootech'},            # снять зоотехнический флаг
    'review.waive_vet': {'vet'},            # снять ветеринарный флаг (VT-*)
    'review.merge': {'zootech'},
    'import.view': {'zootech', 'manager'},
    'import.run': {'zootech'},
    'import.rollback': {'zootech', 'manager'},
    'settings.view': {'zootech', 'vet', 'manager'},
    'settings.zootech': {'zootech'},
    'settings.vet': {'vet'},
    'settings.manager': {'manager'},
    'analytics.view': {'zootech', 'vet', 'operator', 'manager'},  # какие вкладки открыты — в analytics/scope.py
    'analytics.report': {'zootech', 'manager'},                   # прежний отчёт по маститу
    'audit.all': {'manager'},
    'users.manage': {'manager'},
}


class ServiceError(Exception):
    status = 400


class Unauthorized(ServiceError):
    status = 401


class Invalid(ServiceError):
    status = 422


class Forbidden(ServiceError):
    status = 403


class NotFound(ServiceError):
    status = 404


class Blocked(ServiceError):
    status = 409

    def __init__(self, message, details=None):
        super().__init__(message)
        self.details = details or []


@dataclass(frozen=True)
class User:
    id: int
    login: str
    role: str
    full_name: str = ''
    groups: tuple = ()

    def can(self, action):
        return self.role in PERMISSIONS[action]

    def require(self, action):
        if not self.can(action):
            raise Forbidden(f'Роль «{ROLES.get(self.role, self.role)}» не может выполнить это действие')

    def as_dict(self):
        return {'login': self.login, 'full_name': self.full_name or self.login, 'role': self.role,
                'role_title': ROLES.get(self.role, self.role), 'groups': list(self.groups),
                'allowed': sorted(a for a in PERMISSIONS if self.can(a))}


def user_from_row(con, row):
    groups = tuple(r[0] for r in con.execute(
        'SELECT group_name FROM user_group WHERE user_id = ? ORDER BY group_name', (row['id'],)))
    return User(row['id'], row['login'], row['role'], row['full_name'] or row['login'], groups)


def ensure_demo_users(con):
    """Учётные записи без пароля: войти ими нельзя, пока пароль не задан (auth.seed_demo)."""
    for login, role in DEMO_USERS.items():
        db.ensure_user(con, login, role)


def get_user(con, login):
    """Пользователь по логину для тестов и консоли. Веб-запросы идут только через сессию."""
    row = con.execute('SELECT * FROM app_user WHERE login = ? AND is_active = 1', (login,)).fetchone()
    if row is None or row['role'] not in ROLES:
        raise Forbidden('Неизвестный пользователь')
    return user_from_row(con, row)


def require_text(value, what='комментарий', limit=500):
    text = str(value or '').strip()
    if not text:
        raise Invalid(f'Укажите {what}')
    if len(text) > limit:
        raise Invalid(f'Слишком длинный текст: {what}')
    return text


def as_id(value, what='запись'):
    """Положительный идентификатор из запроса."""
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value < 2 ** 53:
        raise Invalid(f'Выберите: {what}')
    return value


@contextmanager
def transaction(con, commit=True):
    con.execute('BEGIN IMMEDIATE')
    try:
        yield
        con.execute('COMMIT' if commit else 'ROLLBACK')
    except BaseException:
        con.execute('ROLLBACK')
        raise


@contextmanager
def writing(con, user, reason, channel='ui'):
    """Одна транзакция: изменения под подписью пользователя и пересчёт флагов."""
    try:
        with transaction(con):
            with db.acting(con, user.id, channel, reason=reason):
                yield
            flags.refresh(con)
    except n.Bad as e:
        raise Invalid(str(e))
    except sqlite3.IntegrityError as e:
        text = str(e)
        if 'UNIQUE' in text:
            text = 'такая запись уже существует'
        raise Invalid(text)


def rows(cursor):
    return [dict(r) for r in cursor]
