"""Командная строка: serve, user, import, flags, show."""
import argparse
import csv
import getpass
import sys
from collections import Counter

from . import db, flags, importer

STATUSES = ['rows', 'inserted', 'updated', 'unchanged', 'merged', 'conflict', 'quarantine']
TITLES = ['строк', 'новых', 'изменено', 'без изм.', 'объедин.', 'конфликт', 'карантин']


def print_report(report):
    print('\n' + ('ЗАГРУЖЕНО' if report['committed'] else 'ПРЕДПРОСМОТР (в базу ничего не записано)'))
    print(f"{'Лист':<20}" + ''.join(f'{t:>10}' for t in TITLES))
    for sheet, c in report['sheets'].items():
        print(f'{sheet:<20}' + ''.join(f'{c.get(s, 0):>10}' for s in STATUSES))
    reasons = Counter((s, (m or '').split(':')[0].split(';')[0]) for s, _, _, m in report['quarantine'])
    if reasons:
        print('\nПричины карантина и конфликтов (первые 15):')
        for (sheet, reason), count in reasons.most_common(15):
            print(f'  {count:>6}  {sheet}: {reason}')
    print('\nПредупреждения:')
    for name, count in sorted(report['warnings'].items()):
        print(f'  {count:>6}  {name}')
    print_flags(report['flags'])


def print_flags(counts):
    print('\nФлаги:')
    for rule, (severity, title) in flags.RULES.items():
        print(f'  {rule}  {counts.get(rule, 0):>6}  [{severity}] {title}')


def show(con, query):
    ids = [r[0] for r in con.execute("""SELECT DISTINCT a.id FROM animal a
        LEFT JOIN animal_identifier i ON i.animal_id = a.id
        WHERE a.record_state <> 'merged' AND (i.value = ? OR a.name = ?)""", (query.upper() if query.upper().startswith('KZT') else query, query))]
    if not ids:
        print('Животное не найдено')
    for aid in ids[:5]:
        p = con.execute('SELECT * FROM v_passport WHERE animal_id = ?', (aid,)).fetchone()
        print('\n' + '=' * 70)
        for key in p.keys():
            if p[key] is not None:
                print(f'  {key:<16}{p[key]}')
        issues = con.execute("""SELECT severity, rule, message FROM dq_issue WHERE animal_id = ? AND status = 'open'
            ORDER BY severity <> 'critical', severity <> 'conflict', severity <> 'gap', rule""", (aid,)).fetchall()
        print(f'\n  Флаги ({len(issues)}):')
        for i in issues[:20]:
            print(f'    [{i[0]}] {i[1]} {i[2]}')
        print('\n  Последние события:')
        for e in con.execute('SELECT date, event, details FROM v_timeline WHERE animal_id = ? ORDER BY date DESC LIMIT 15', (aid,)):
            print(f'    {e[0]}  {e[1]:<18} {e[2]}')
    if len(ids) > 5:
        print(f'\nНайдено {len(ids)}, показаны первые 5')


def create_user(con, args):
    """Первая учётная запись создаётся тем, у кого есть доступ к файлу базы."""
    from .service import core, users
    password = getpass.getpass('Пароль: ')
    if password != getpass.getpass('Повторите пароль: '):
        raise SystemExit('Пароли не совпадают')
    console = core.User(db.ensure_user(con, 'console', 'admin'), 'console', 'manager')
    try:
        users.create(con, console, {'login': args.login, 'full_name': args.name, 'role': args.role,
                                    'groups': args.group, 'password': password})
    except core.ServiceError as e:
        raise SystemExit(str(e))
    print(f'Создана учётная запись {args.login}')


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(prog='python -m passport')
    ap.add_argument('--db', default='passport.db')
    sub = ap.add_subparsers(dest='command', required=True)
    p = sub.add_parser('import', help='загрузить книгу Excel (без --commit — предпросмотр)')
    p.add_argument('file')
    p.add_argument('--commit', action='store_true')
    p.add_argument('--user', default='import')
    p.add_argument('--errors', help='CSV со строками в карантине')
    sub.add_parser('flags', help='пересчитать флаги')
    p = sub.add_parser('show', help='паспорт по инв. №, ИНЖ или кличке')
    p.add_argument('query')
    p = sub.add_parser('serve', help='запустить веб-интерфейс на localhost')
    p.add_argument('--port', type=int, default=8000)
    p.add_argument('--demo', action='store_true', help='демо-аккаунты с паролями из passport/demo_accounts.json')
    p = sub.add_parser('user', help='создать учётную запись (пароль спрашивается скрытым вводом)')
    p.add_argument('login')
    p.add_argument('--name', required=True, help='ФИО')
    p.add_argument('--role', required=True, choices=['zootech', 'vet', 'operator', 'manager'])
    p.add_argument('--group', action='append', default=[], help='участок оператора, можно несколько раз')
    args = ap.parse_args()
    if args.command == 'serve':
        import uvicorn  # нужен только веб-серверу

        from .api import create_app
        print(f'Откройте http://127.0.0.1:{args.port}  (остановить: Ctrl+C)')
        if args.demo:
            print('ДЕМО-РЕЖИМ: пароли демо-аккаунтов общеизвестны, не используйте с настоящими данными в сети.')
        uvicorn.run(create_app(args.db, demo=args.demo), host='127.0.0.1', port=args.port, log_level='warning')
        return
    con = db.connect(args.db)
    if args.command == 'user':
        create_user(con, args)
    elif args.command == 'import':
        try:
            report = importer.import_file(con, args.file, login=args.user, commit=args.commit)
        except importer.BookError as e:
            raise SystemExit(str(e))
        print_report(report)
        if args.errors:
            with open(args.errors, 'w', newline='', encoding='utf-8-sig') as f:
                w = csv.writer(f, delimiter=';')
                w.writerow(['Лист', 'Строка', 'Статус', 'Причина'])
                w.writerows(report['quarantine'])
    elif args.command == 'flags':
        con.execute('BEGIN IMMEDIATE')
        counts = flags.refresh(con)
        con.execute('COMMIT')
        print_flags(counts)
    else:
        show(con, args.query)
    con.close()


if __name__ == '__main__':
    main()
