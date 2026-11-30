"""HTTP API и раздача веб-интерфейса.

Все маршруты /api, кроме входа и списка демо-аккаунтов, требуют сессию. Сессия — cookie
HttpOnly + SameSite=Strict; изменяющие запросы дополнительно требуют заголовок X-Requested-With.
Локальный запуск слушает только localhost; на хостинге (scripts/hosted.py) HTTPS обеспечивает прокси.
"""
import csv
import io
import json
import mimetypes
from pathlib import Path

from fastapi import Depends, FastAPI, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import analytics, db, flags
from .analytics import dashboard as dashboard_view, export as analytics_export, scope as analytics_scope
from .service import access, auth, batches, config, core, document, events, fast, group, queries, records, review, scan, tasks, users, voice

WEB = Path(__file__).parent / 'web'
COOKIE = 'passport_session'
MAX_BODY = 64 * 1024
mimetypes.add_type('application/manifest+json', '.webmanifest')
PUBLIC = {'/api/auth/login', '/api/auth/demo'}


def pages(user):
    """Разделы меню, открытые роли."""
    out = ['today', 'fast', 'dashboard', 'animals', 'journal']
    for page, action in (('review', 'review.quarantine'), ('imports', 'import.view'), ('settings', 'settings.view'),
                         ('analytics', 'analytics.view'), ('users', 'users.manage')):
        if user.can(action):
            out.append(page)
    if user.can('event.vet_procedure') or user.can('record.cancel_any'):
        out.append('group')
    return out


async def body(request: Request):
    """Тело запроса: небольшой JSON-объект."""
    content = bytearray()
    async for chunk in request.stream():
        content += chunk
        if len(content) > MAX_BODY:
            raise core.Invalid('Слишком большой запрос')
    try:
        data = json.loads(content or b'{}')
    except (ValueError, RecursionError):
        raise core.Invalid('Тело запроса должно быть в формате JSON')
    if not isinstance(data, dict):
        raise core.Invalid('Ожидается объект JSON')
    return data


def create_app(db_path, demo=False, hosts=()):
    """hosts — имена сайта сверх localhost, по которым принимаются запросы (для размещения на хостинге)."""
    con = db.connect(db_path)
    con.execute('PRAGMA journal_mode = WAL')
    if demo:
        auth.seed_demo(con)
    with core.transaction(con):  # после миграции или обновления правил флаги должны быть актуальны
        flags.refresh(con)
    con.close()

    # справка /docs отключена: она открыта без входа и грузит внешние скрипты
    app = FastAPI(title='Цифровой паспорт КРС', version='0.3', docs_url=None, redoc_url=None, openapi_url=None)

    @app.exception_handler(core.ServiceError)
    def service_error(request, error):
        return JSONResponse({'error': str(error), 'details': getattr(error, 'details', [])}, status_code=error.status)

    @app.exception_handler(RequestValidationError)
    def bad_request(request, error):
        return JSONResponse({'error': 'Неверные параметры запроса', 'details': []}, status_code=422)

    @app.middleware('http')
    async def protect(request, call_next):
        path = request.url.path
        if path.startswith('/api/') and request.method not in ('GET', 'HEAD') \
                and request.headers.get('x-requested-with') != 'passport':
            await _drain(request)  # иначе клиент получает обрыв соединения вместо ответа 403
            response = JSONResponse({'error': 'Запрос отклонён: нет заголовка X-Requested-With', 'details': []}, 403)
        else:
            response = await call_next(request)
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['localhost', '127.0.0.1', *hosts])

    def connection():
        c = db.open_db(db_path)
        try:
            yield c
        finally:
            c.close()

    def current(request: Request, c=Depends(connection)):
        return auth.authenticate(c, request.cookies.get(COOKIE), demo)

    get, post = app.get, app.post
    C, U, B = Depends(connection), Depends(current), Depends(body)

    def session_info(user):
        return {**user.as_dict(), 'sections': sorted(access.sections(user)), 'pages': pages(user)}

    # ---------- вход ----------

    @get('/api/auth/demo')
    def demo_accounts(c=C):
        """Только в демо-режиме: подсказки для кнопок на экране входа. Пароль всё равно проверяется."""
        if not demo:
            return []
        active = {r[0] for r in c.execute('SELECT login FROM app_user WHERE is_demo = 1 AND is_active = 1')}
        return [{'login': a['login'], 'password': a['password'], 'full_name': a['full_name'],
                 'role_title': core.ROLES[a['role']], 'groups': a.get('groups', [])}
                for a in auth.demo_accounts() if a['login'] in active]

    @post('/api/auth/login')
    def login(request: Request, data: dict = B, c=C):
        token, user = auth.login(c, data.get('login'), data.get('password'), demo)
        response = JSONResponse(session_info(user))
        response.set_cookie(COOKIE, token, max_age=auth.SESSION_HOURS * 3600, httponly=True, samesite='strict',
                            secure=request.url.scheme == 'https', path='/')
        return response

    @post('/api/auth/logout')
    def logout(request: Request, user=U, c=C):
        auth.logout(c, request.cookies.get(COOKIE))
        response = JSONResponse({'ok': True})
        response.delete_cookie(COOKIE, path='/')
        return response

    @get('/api/auth/me')
    def me(user=U):
        return session_info(user)

    @post('/api/auth/password')
    def password(request: Request, data: dict = B, user=U, c=C):
        return auth.change_own_password(c, user, request.cookies.get(COOKIE), data)

    # ---------- данные ----------

    @get('/api/refs')
    def refs(user=U, c=C):
        return queries.refs(c, user)

    @get('/api/dashboard')
    def dashboard(user=U, c=C):
        return queries.dashboard(c, user)

    @get('/api/animals')
    def animals(q: str = '', completeness: str = '', group: str = '', rule: str = '', status: str = '',
                limit: int = 50, offset: int = 0, user=U, c=C):
        return queries.search(c, user, q, completeness, group, rule, status, limit, offset)

    @get('/api/animals/{animal_id}')
    def animal(animal_id: int, user=U, c=C):
        return queries.passport(c, user, _id(animal_id))

    @app.patch('/api/animals/{animal_id}')
    def edit_animal(animal_id: int, user=U, data: dict = B, c=C):
        return events.edit_animal(c, user, _id(animal_id), data)

    @get('/api/animals/{animal_id}/history')
    def history(animal_id: int, include_import: bool = False, limit: int = 100, offset: int = 0, user=U, c=C):
        return queries.history(c, user, _id(animal_id), include_import, limit, offset)

    @post('/api/animals/{animal_id}/events/{kind}')
    def add_event(animal_id: int, kind: str, user=U, data: dict = B, c=C):
        return events.add_event(c, user, _id(animal_id), kind, data)

    # ---------- задачи на сегодня ----------

    @get('/api/tasks')
    def today_tasks(user=U, c=C):
        return tasks.today(c, user)

    # ---------- групповой ввод ----------

    @get('/api/group/options')
    def group_options(user=U, c=C):
        return group.options(c, user)

    @get('/api/group/animals')
    def group_animals(group_name: str = Query('', alias='group'), type: str = '', date: str = '', user=U, c=C):
        return group.animals(c, user, group_name, type, date)

    @get('/api/group/entries')
    def group_entries(user=U, c=C):
        return group.recent(c, user)

    @post('/api/group/procedures')
    def group_save(user=U, data: dict = B, c=C):
        return group.save(c, user, data)

    @post('/api/group/entries/{entry_id}/cancel')
    def group_cancel(entry_id: int, user=U, data: dict = B, c=C):
        return group.cancel(c, user, _id(entry_id), data)

    # ---------- QR-сканер ----------

    @get('/api/scan')
    def scan_code(code: str = '', open: str = 'passport', user=U, c=C):
        return scan.resolve(c, user, code, open)

    # ---------- выписки из паспорта ----------

    @get('/api/animals/{animal_id}/documents')
    def documents(animal_id: int, user=U, c=C):
        return document.listing(c, user, _id(animal_id))

    @post('/api/animals/{animal_id}/documents')
    def issue_document(animal_id: int, user=U, data: dict = B, c=C):
        return document.issue(c, user, _id(animal_id), data)

    @get('/api/documents/{document_id}')
    def get_document(document_id: int, user=U, c=C):
        return document.get(c, user, _id(document_id))

    # ---------- быстрое внесение ----------

    @get('/api/fast/config')
    def fast_config(user=U, c=C):
        return fast.config(c, user)

    @get('/api/fast/search')
    def fast_search(q: str = '', user=U, c=C):
        return fast.search(c, user, q)

    @get('/api/fast/animals/{animal_id}')
    def fast_card(animal_id: int, user=U, c=C):
        return fast.card(c, user, _id(animal_id))

    @get('/api/fast/entries')
    def fast_recent(limit: int = 20, user=U, c=C):
        return fast.recent(c, user, limit)

    @post('/api/fast/voice')
    def fast_voice(user=U, data: dict = B, c=C):
        return voice.parse(c, user, data)

    @post('/api/fast/entries')
    def fast_save(user=U, data: dict = B, c=C):
        return fast.save(c, user, data)

    @get('/api/records/{kind}/{record_id}')
    def record(kind: str, record_id: int, user=U, c=C):
        return records.get(c, user, kind, _id(record_id))

    @app.patch('/api/records/{kind}/{record_id}')
    def edit_record(kind: str, record_id: int, user=U, data: dict = B, c=C):
        return records.edit(c, user, kind, _id(record_id), data)

    @post('/api/records/{kind}/{record_id}/cancel')
    def cancel_record(kind: str, record_id: int, user=U, data: dict = B, c=C):
        return records.cancel(c, user, kind, _id(record_id), data)

    @get('/api/quarantine')
    def quarantine(sheet: str = '', state: str = '', limit: int = 50, offset: int = 0, user=U, c=C):
        return review.quarantine(c, user, sheet, state, limit, offset)

    @post('/api/quarantine/{row_id}/decision')
    def quarantine_decision(row_id: int, user=U, data: dict = B, c=C):
        return review.decide_quarantine(c, user, _id(row_id), data)

    @get('/api/issues')
    def issues(rule: str = '', status: str = 'open', severity: str = '', limit: int = 50, offset: int = 0,
               user=U, c=C):
        return review.issues(c, user, rule, status, severity, limit, max(0, min(offset, 10 ** 9)))

    @post('/api/issues/{issue_id}/decision')
    def issue_decision(issue_id: int, user=U, data: dict = B, c=C):
        return review.decide_issue(c, user, _id(issue_id), data)

    @get('/api/duplicates')
    def duplicates(user=U, c=C):
        return review.duplicates(c, user)

    @post('/api/duplicates/{animal_id}/decision')
    def duplicate_decision(animal_id: int, user=U, data: dict = B, c=C):
        return review.decide_card(c, user, _id(animal_id), data)

    @get('/api/audit')
    def audit(channel: str = '', entity: str = '', author: str = '', limit: int = 100, offset: int = 0,
              user=U, c=C):
        return queries.audit(c, user, channel, entity, author, limit, offset)

    @get('/api/imports')
    def imports(user=U, c=C):
        return batches.listing(c, user)

    @post('/api/imports')
    async def upload(request: Request, filename: str = 'upload.xlsx', commit: bool = False, user=U, c=C):
        """Тело запроса — сам файл .xlsx. Без commit=true это предпросмотр."""
        content = bytearray()
        async for chunk in request.stream():
            content += chunk
            if len(content) > batches.MAX_UPLOAD:
                raise core.Invalid('Файл больше 25 МБ')
        user.require('import.run')  # после чтения тела, чтобы отказ дошёл до клиента
        return await run_in_threadpool(batches.upload, c, user, bytes(content), filename, commit)

    @get('/api/imports/{batch_id}/errors.csv')
    def errors(batch_id: int, user=U, c=C):
        out = io.StringIO()
        writer = csv.writer(out, delimiter=';')
        writer.writerow(['Лист', 'Строка', 'Статус', 'Причина'])
        for r in batches.errors(c, user, _id(batch_id)):
            # защита от формул при открытии в Excel
            writer.writerow([("'" + v) if isinstance(v, str) and v[:1] in '=+-@' else v for v in r.values()])
        return Response(out.getvalue().encode('utf-8-sig'), media_type='text/csv',
                        headers={'Content-Disposition': f'attachment; filename="batch-{batch_id}-errors.csv"'})

    @post('/api/imports/{batch_id}/rollback')
    def rollback(batch_id: int, user=U, data: dict = B, c=C):
        return batches.rollback(c, user, _id(batch_id), data)

    @get('/api/settings')
    def get_settings(user=U, c=C):
        return config.listing(c, user)

    @app.put('/api/settings/{key}')
    def put_setting(key: str, user=U, data: dict = B, c=C):
        return config.change(c, user, key, data)

    @get('/api/users')
    def list_users(user=U, c=C):
        return users.listing(c, user)

    @post('/api/users')
    def create_user(user=U, data: dict = B, c=C):
        return users.create(c, user, data)

    @app.patch('/api/users/{user_id}')
    def update_user(user_id: int, user=U, data: dict = B, c=C):
        return users.update(c, user, _id(user_id), data)

    @get('/api/activity')
    def activity(days: int = 30, user=U, c=C):
        return users.activity(c, user, days)

    @get('/api/analytics')
    def analytics_overview(user=U, c=C):
        user.require('analytics.view')
        return dashboard_view.overview(c, user)

    def report_of(c, user, name, months, group, price, cost, head, full=False):
        user.require('analytics.view')
        if name not in analytics_scope.TITLES:
            raise core.NotFound('Вкладка не найдена')
        return analytics_export.build(c, user, name, months, group, {'price': price, 'cost': cost, 'head': head}, full)

    @get('/api/analytics/{name}/report')
    def analytics_report(name: str, months: str = '', group: str = '', price: str = '', cost: str = '', head: str = '',
                         user=U, c=C):
        return report_of(c, user, name, months, group, price, cost, head)

    @get('/api/analytics/{name}/export.csv')
    def analytics_csv(name: str, months: str = '', group: str = '', price: str = '', cost: str = '', head: str = '',
                      user=U, c=C):
        report = report_of(c, user, name, months, group, price, cost, head, full=True)
        return Response(analytics_export.to_csv(report), media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="{report["filename"]}.csv"'})

    @get('/api/analytics/{name}')
    def analytics_tab(name: str, months: str = '', group: str = '', price: str = '', cost: str = '', head: str = '',
                      user=U, c=C):
        user.require('analytics.view')
        if name in analytics_scope.TITLES:
            return dashboard_view.tab(c, user, name, months, group, {'price': price, 'cost': cost, 'head': head})
        user.require('analytics.report')
        result = analytics.run(c, user, name)
        if result is None:
            raise core.NotFound('Модуль не найден')
        return result

    app.mount('/', StaticFiles(directory=WEB, html=True), name='web')
    return app


async def _drain(request):
    """Дочитать тело отклонённого запроса (не больше допустимой загрузки)."""
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > batches.MAX_UPLOAD:
            break


def _id(value):
    if not 0 < value < 2 ** 53:
        raise core.NotFound('Не найдено')
    return value
