"""Размещение демонстрации на хостинге (Render) с вымышленными данными.

    python scripts/hosted.py build   # при сборке: создать hosted.db из вымышленного стада
    python scripts/hosted.py serve   # при запуске: открыть сайт

Сайт работает в демо-режиме: на экране входа есть кнопки всех ролей, чтобы проверяющий мог пройти приложение
целиком. Это допустимо только потому, что все данные вымышлены. Загружать на такой сайт настоящие данные нельзя:
войти может любой, кто знает адрес.

Переменные окружения:
    RENDER_EXTERNAL_HOSTNAME  адрес сайта, его задаёт Render
    PASSPORT_HOSTS            другие разрешённые имена сайта через запятую
    PORT                      порт (по умолчанию 10000)
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from passport import db, importer  # noqa: E402
from passport.service import core, events  # noqa: E402
from scripts import synthetic_herd  # noqa: E402
from scripts.make_demo_file import write_xlsx  # noqa: E402

DATABASE = ROOT / 'hosted.db'
PROTECT_NOTE = 'Вымышленное стадо для демонстрации'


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
            protect(con)
        finally:
            con.close()
    rows = sum(sheet['rows'] for sheet in report['sheets'].values())
    print(f'База собрана: строк {rows}, ждут разбора {len(report["quarantine"])}')
    return report


def protect(con):
    """Не дать стереть стадо кнопкой «Откатить»: одна карточка правится после загрузки.

    Приложение не откатывает загрузку, поверх которой есть ручные изменения. Загрузки, которые проверяющий
    сделает сам, откатываются как обычно.
    """
    console = core.User(db.ensure_user(con, 'console', 'admin'), 'console', 'zootech')
    animal = con.execute("SELECT min(id) FROM animal WHERE source = 'import'").fetchone()[0]
    events.edit_animal(con, console, animal, {'note': PROTECT_NOTE, 'reason': 'защита начальных данных демонстрации'})


def allowed_hosts(environment):
    names = [environment.get('RENDER_EXTERNAL_HOSTNAME', ''), *environment.get('PASSPORT_HOSTS', '').split(',')]
    return [name.strip() for name in names if name.strip()]


def serve():
    import uvicorn

    from passport.api import create_app
    if not DATABASE.exists():
        build()
    app = create_app(DATABASE, demo=True, hosts=allowed_hosts(os.environ))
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
