"""Размещение демонстрации на хостинге (Render) с вымышленными данными.

    python scripts/hosted.py build   # при сборке: создать hosted.db из вымышленного стада
    python scripts/hosted.py serve   # при запуске: завести аккаунты и открыть сайт

Переменные окружения:
    JURY_PASSWORD             пароль аккаунтов проверяющих (обязателен, не короче 12 знаков);
                              задаётся в панели хостинга и в репозиторий не попадает
    RENDER_EXTERNAL_HOSTNAME  адрес сайта, его задаёт Render
    PASSPORT_HOSTS            другие разрешённые имена сайта через запятую
    PORT                      порт (по умолчанию 10000)

Демо-режим не включается: общеизвестных паролей на публичном сайте нет.
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from passport import db, importer  # noqa: E402
from passport.service import auth, core, users  # noqa: E402
from scripts import synthetic_herd  # noqa: E402
from scripts.make_demo_file import write_xlsx  # noqa: E402

DATABASE = ROOT / 'hosted.db'
MIN_PASSWORD = 12
# логин, имя в шапке, роль, участки
ACCOUNTS = (
    ('jury-boss', 'Руководитель (данные вымышлены)', 'manager', []),
    ('jury-zoo', 'Зоотехник (данные вымышлены)', 'zootech', []),
    ('jury-vet', 'Ветврач (данные вымышлены)', 'vet', []),
    ('jury-milk', 'Оператор дойки (данные вымышлены)', 'operator', ['Раздой', 'Дойное 1', 'Дойное 2']),
    ('jury-maternity', 'Оператор родильного (данные вымышлены)', 'operator',
     ['Сухостой', 'Родильное', 'Новотельные', 'Профилакторий']),
)


def build(target=DATABASE, today=None):
    """Собрать базу заново: вымышленная книга Excel проходит обычный импорт приложения."""
    with tempfile.TemporaryDirectory() as folder:
        book = Path(folder) / 'synthetic.xlsx'
        write_xlsx(book, synthetic_herd.sheets(today))
        for suffix in ('', '-wal', '-shm'):
            Path(f'{target}{suffix}').unlink(missing_ok=True)
        con = db.connect(target)
        try:
            report = importer.import_file(con, book, commit=True)
        finally:
            con.close()
    rows = sum(sheet['rows'] for sheet in report['sheets'].values())
    print(f'База собрана: строк {rows}, ждут разбора {len(report["quarantine"])}')
    return report


def accounts(target, password):
    """Создать аккаунты проверяющих или обновить их пароль."""
    if len(password or '') < MIN_PASSWORD:
        raise SystemExit(f'Задайте переменную JURY_PASSWORD длиной не меньше {MIN_PASSWORD} знаков')
    con = db.connect(target)
    try:
        console = core.User(db.ensure_user(con, 'console', 'admin'), 'console', 'manager')
        for login, name, role, groups in ACCOUNTS:
            if con.execute('SELECT 1 FROM app_user WHERE login = ?', (login,)).fetchone():
                con.execute('UPDATE app_user SET password_hash = ?, is_active = 1 WHERE login = ?',
                            (auth.hash_password(password), login))
            else:
                users.create(con, console, {'login': login, 'full_name': name, 'role': role, 'groups': groups,
                                            'password': password})
    finally:
        con.close()


def allowed_hosts(environment):
    names = [environment.get('RENDER_EXTERNAL_HOSTNAME', ''), *environment.get('PASSPORT_HOSTS', '').split(',')]
    return [name.strip() for name in names if name.strip()]


def serve():
    import uvicorn

    from passport.api import create_app
    if not DATABASE.exists():
        build()
    accounts(DATABASE, os.environ.get('JURY_PASSWORD'))
    app = create_app(DATABASE, hosts=allowed_hosts(os.environ))
    # HTTPS завершается на прокси хостинга: по его заголовкам cookie получает признак Secure
    uvicorn.run(app, host='0.0.0.0', port=int(os.environ.get('PORT') or 10000), proxy_headers=True,
                forwarded_allow_ips='*', log_level='warning')


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    command = sys.argv[1] if len(sys.argv) == 2 else ''
    if command == 'build':
        build()
    elif command == 'serve':
        serve()
    else:
        raise SystemExit(__doc__)
