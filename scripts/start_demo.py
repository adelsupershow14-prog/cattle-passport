"""Запуск демо одной командой: проверяет окружение, при первом запуске создаёт демо-базу и открывает браузер.

    python scripts/start_demo.py [путь к книге Excel]

Путь нужен только при первом запуске, если книга лежит не в папке проекта.
Порт задаётся переменной PORT (по умолчанию 8000); NO_BROWSER=1 — не открывать браузер.
"""
import importlib.util
import os
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from passport import db, importer  # noqa: E402
from scripts.make_demo_file import demo, write_xlsx  # noqa: E402

DEMO_IMPORT = 'demo_import.xlsx'
NO_DATA = """Нет данных для демо.
Файл с набором данных кейса (Excel) в репозиторий не входит: возьмите его у организаторов или заказчика.
Затем сделайте одно из двух:
  1) положите файл .xlsx в папку проекта: {root}
     и запустите start-demo.cmd ещё раз;
  2) или перетащите файл .xlsx мышью на start-demo.cmd."""


class Stop(Exception):
    """Запустить нельзя: текст объясняет, что сделать."""


def find_excel(root, given=None):
    """Книга с данными: указанная явно или единственная подходящая в папке проекта."""
    if given:
        path = Path(given).expanduser()
        if not path.is_file() or path.suffix.lower() != '.xlsx':
            raise Stop(f'Файл не найден или это не .xlsx: {path}')
        return path
    found = sorted(p for p in root.glob('*.xlsx') if p.name != DEMO_IMPORT and not p.name.startswith('~$'))
    preferred = [p for p in found if 'набор' in p.name.lower() or p.name.lower().startswith('кейс')]
    for group in (preferred, found):
        if len(group) == 1:
            return group[0]
    if not found:
        raise Stop(NO_DATA.format(root=root))
    names = '\n'.join(f'  {p.name}' for p in found)
    raise Stop(f'В папке несколько книг Excel:\n{names}\nПеретащите нужную мышью на start-demo.cmd.')


def _import(excel, target, say):
    """Импорт во временный файл: неудачная загрузка не оставляет после себя неполную базу."""
    partial = target.with_name(target.name + '.partial')
    partial.unlink(missing_ok=True)
    say(f'Первый запуск: загружаю данные из «{excel.name}». Это занимает около минуты…')
    con = db.connect(partial)
    try:
        report = importer.import_file(con, excel, commit=True)
    except Exception as e:
        con.close()
        partial.unlink(missing_ok=True)
        reason = str(e) if isinstance(e, importer.BookError) else type(e).__name__
        raise Stop(f'Не удалось загрузить «{excel.name}»: {reason}.\nНужна книга с девятью листами набора данных кейса.')
    con.close()
    partial.replace(target)
    rows = sum(sheet['rows'] for sheet in report['sheets'].values())
    say(f'Загружено строк: {rows - len(report["quarantine"])} из {rows}, ждут разбора: {len(report["quarantine"])}.')


def prepare(root=ROOT, excel=None, say=print):
    """Путь к готовой демо-базе. Существующая demo.db не изменяется."""
    target = root / 'demo.db'
    if target.exists():
        if excel:
            say('Демо-база уже есть, файл Excel не загружается. Чтобы начать заново, переименуйте demo.db.')
    elif (root / 'passport.db').exists() and not excel:
        source, copy = sqlite3.connect(root / 'passport.db'), sqlite3.connect(target)
        source.backup(copy)
        source.close()
        copy.close()
        say('Создана demo.db — копия passport.db.')
    else:
        _import(find_excel(root, excel), target, say)
    sample = root / DEMO_IMPORT
    if not sample.exists():  # книга для показа «предпросмотр → применить → откатить»
        try:
            con = db.open_db(target)
            try:
                write_xlsx(sample, demo(con))
            finally:
                con.close()
            say(f'Создан {DEMO_IMPORT} для показа импорта.')
        except (Exception, SystemExit) as e:  # демо работает и без этой книги
            say(f'{DEMO_IMPORT} не создан: {e}')
    return target


def listening(port):
    with socket.socket() as s:
        s.settimeout(1)
        return s.connect_ex(('127.0.0.1', port)) == 0


def _open_when_ready(url, port):
    for _ in range(120):
        if listening(port):
            webbrowser.open(url)
            return
        time.sleep(0.5)


def main(argv):
    sys.stdout.reconfigure(encoding='utf-8')
    port = int(os.environ.get('PORT') or 8000)
    url = f'http://127.0.0.1:{port}'
    browser = not os.environ.get('NO_BROWSER')
    if listening(port):
        print(f'Порт {port} уже занят: вероятно, демо запущено — {url}\n'
              'Если это старая копия, закройте её окно и запустите ещё раз.')
        if browser:
            webbrowser.open(url)
        return 0
    if sys.version_info < (3, 11):
        print(f'Нужен Python 3.13 (проверено на нём), а найден {sys.version.split()[0]}.')
        return 1
    missing = [m for m in ('fastapi', 'uvicorn') if importlib.util.find_spec(m) is None]
    if missing:
        print(f'Не установлены библиотеки: {", ".join(missing)}. Выполните один раз в папке проекта:\n'
              '  python -m pip install -r requirements.txt')
        return 1
    try:
        target = prepare(ROOT, argv[0] if argv else None)
    except Stop as e:
        print(e)
        return 1
    import uvicorn  # проверено выше
    from passport.api import create_app

    app = create_app(target, demo=True)
    print(f'Демо запущено: {url}\nНе закрывайте это окно. Остановить: Ctrl+C.\n'
          'ДЕМО-РЕЖИМ: пароли демо-аккаунтов общеизвестны, не используйте с настоящими данными в сети.')
    if browser:
        threading.Thread(target=_open_when_ready, args=(url, port), daemon=True).start()
    uvicorn.run(app, host='127.0.0.1', port=port, log_level='warning')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
