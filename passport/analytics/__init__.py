"""Дополнительная аналитика / инициатива.

Чтобы добавить модуль, создайте файл в этой папке с объектом MODULE и впишите его в MODULES:

    MODULE = Module(
        id='mastitis', title='Повторные маститы', description='…',
        run=lambda con, user: {'columns': ['Инв. №', 'Случаев'], 'rows': [[1055, 3]], 'notes': ['…']},
    )

run получает соединение с базой только для чтения и пользователя, возвращает таблицу.
Строка может содержать ссылку на паспорт: {'animal_id': 58, 'text': '1055'}.
"""
from dataclasses import dataclass
from typing import Callable

from . import mastitis


@dataclass(frozen=True)
class Module:
    id: str
    title: str
    description: str
    run: Callable


MODULES = [Module(**mastitis.MODULE)]


def listing():
    return [{'id': m.id, 'title': m.title, 'description': m.description} for m in MODULES]


def run(con, user, module_id):
    """Выполнить модуль; запись в базу на это время запрещена. Доступ проверяет вызывающий."""
    module = next((m for m in MODULES if m.id == module_id), None)
    if module is None:
        return None
    con.execute('PRAGMA query_only = ON')
    try:
        return {'id': module.id, 'title': module.title, 'columns': [], 'rows': [], 'notes': [],
                **module.run(con, user)}
    finally:
        con.execute('PRAGMA query_only = OFF')
