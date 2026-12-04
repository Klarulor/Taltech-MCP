# TalTech MCP

> **ТЕСТОВЫЙ ПРОЕКТ. НЕОФИЦИАЛЬНО. НЕ РЕКОМЕНДАЦИЯ К ИСПОЛЬЗОВАНИЮ.**
> Этот проект не призывает подключаться к рабочим системам TalTech. Такой доступ может быть запрещён уже сейчас или стать запрещённым в будущем, даже если технически возможен. Перед использованием реальных данных и аккаунтов проверьте актуальные правила и получите разрешение TalTech для своего сценария. Для воспроизведения тестов используйте синтетические данные из `fixtures/`. Проект не связан с TalTech и не одобрен университетом.

Один локальный шлюз только для чтения. REST и MCP используют одну модель данных. Нет автоматического входа в Uni-ID, чтения cookies, копирования сессий, записи на экзамены, отправки работ, доступа к аккаунтам других студентов или публикации сервера наружу.

## Источники и ограничения

| Источник | Реализовано | Не реализовано / что требуется |
| --- | --- | --- |
| Moodle TalTech | Штатный REST: текущий пользователь, список его курсов и доступные предстоящие события | Нужен токен сервиса, явно разрешённый администратором для этого клиента, с доступом к трём функциям ниже. Выдачу токена студенту или доступ к функциям на TalTech не проверяли. Moodle предоставляет только свой upcoming view, не полный архив. |
| ÕIS | Курсы, оценки и экзамены или события из локального JSON-снимка | Не найден публично документированный студенческий API TalTech ÕIS. Это нормализованный формат проекта, не родной формат выгрузки ÕIS. Снимок нужно сформировать вручную из данных, которые разрешено использовать. Записи в ÕIS нет. |
| TalTech | Официальные ссылки на сервисы и чтение сохранённого iCalendar-расписания, включая повторения и исключения | ICS нужно получить из разрешённого источника самостоятельно либо подготовить вручную. Не предполагается, что TalTech всегда выдаёт ICS. Живой API студенческого портала не подключён. |

Справка: [TalTech: Moodle и студенческий портал](https://taltech.ee/uudised/uue-tudengi-meelespea-2026), [публичное расписание](https://tunniplaan.taltech.ee/#/public), [условия TalTech Moodle](https://moodle.taltech.ee/local/staticpage/view.php?lang=en&page=terms_of_service_2024_v1), [Moodle Web Service API](https://docs.moodle.org/dev/Web_service_API_functions).

## Запуск на синтетических данных

Python 3.11+. В командах ниже показаны Linux/macOS. Не добавляйте реальные снимки или секреты в Git.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
export TALTECH_API_KEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')"
export TALTECH_OIS_JSON=fixtures/ois.example.json
export TALTECH_TIMETABLE_ICS=fixtures/timetable.example.ics
.venv/bin/taltech-gateway http --port 8765
```

HTTP слушает только `127.0.0.1`. Ключ HTTP-шлюза не совпадает с Moodle-токеном. Для отдельного процесса передайте тот же HTTP-ключ через окружение безопасным способом; не копируйте значение в команды, логи и конфигурацию проекта.

```sh
curl -fsS -H "Authorization: Bearer ${TALTECH_API_KEY}" \
  http://127.0.0.1:8765/v1/ois/grades

curl -fsS -G -H "Authorization: Bearer ${TALTECH_API_KEY}" \
  --data-urlencode 'start=2027-01-11T00:00:00+02:00' \
  --data-urlencode 'end=2027-02-01T00:00:00+02:00' \
  http://127.0.0.1:8765/v1/taltech/events
```

### REST

| Метод и путь | Что возвращает |
| --- | --- |
| `GET /healthz` | Жив ли шлюз, без проверки внешнего доступа и без Bearer |
| `GET /v1/sources` | Какие провайдеры настроены; это не подтверждение доступности |
| `GET /v1/taltech/links` | Официальные ссылки |
| `GET /v1/{moodle|ois}/courses` | Курсы |
| `GET /v1/ois/grades` | Оценки из локального снимка |
| `GET /v1/{moodle|ois|taltech}/events?start=…&end=…` | События с временем начала в интервале `[start, end)` |
| `GET /openapi.json` | OpenAPI со схемами REST |

`start` и `end` — ISO 8601 с часовым поясом, максимум 90 дней. Для ICS без TZID используется Europe/Tallinn; дату начала события на весь день отдельно отмечаем `all_day`. Шлюз возвращает 503, когда источник не настроен, недоступен или формат некорректен; 422 — для неверных аргументов. Браузерный доступ с Origin не поддерживается.

### MCP

STDIO — рекомендуемый способ подключения локального клиента: запустите `.venv/bin/taltech-gateway stdio` как дочерний процесс клиента, передав только нужные переменные окружения.

```json
{
  "mcpServers": {
    "taltech": {
      "command": "/absolute/path/Taltech-MCP/.venv/bin/taltech-gateway",
      "args": ["stdio"],
      "env": {
        "TALTECH_OIS_JSON": "/absolute/path/Taltech-MCP/fixtures/ois.example.json",
        "TALTECH_TIMETABLE_ICS": "/absolute/path/Taltech-MCP/fixtures/timetable.example.ics"
      }
    }
  }
}
```

Streamable HTTP: `http://127.0.0.1:8765/mcp/` (со слешем), заголовок `Authorization: Bearer …`. Это локальная Bearer-аутентификация, не публичный MCP OAuth-сервер. Инструменты: `student_sources`, `student_courses(source)`, `student_grades`, `student_events(source,start,end)`. Перед подключением к ИИ отдельно проверьте, где клиент обрабатывает и хранит ответы; реальные оценки и расписание могут содержать персональные данные.

### Разрешённый Moodle Web Service

Если администратор выдал токен для этого клиента, передайте его через `TALTECH_MOODLE_TOKEN`. Шлюз использует строго `https://moodle.taltech.ee/webservice/rest/server.php` и функции `core_webservice_get_site_info`, `core_enrol_get_users_courses`, `core_calendar_get_calendar_upcoming_view`. Читающие RPC идут в теле HTTPS POST, чтобы токен не попадал в URL; редиректы не выполняются, ID нельзя выбрать извне. Это не метод получения токена через SSO или копирования его из приложения.

### Локальные импорты

Схема ÕIS v1: [пример JSON](fixtures/ois.example.json). Типы событий: `exam`, `class`, `deadline`, `calendar`. Времена обязаны содержать смещение или `Z`. Для iCalendar используйте [пример ICS](fixtures/timetable.example.ics). Импорты читаются из заданного локального пути, без загрузки с URL; лимит файла 2 МиБ. События не являются доказательством обязательного присутствия или доступности слота. Данные не кэшируются в шлюзе, но могут остаться в клиенте.

## Контроль качества

```sh
.venv/bin/python -m pytest -q
.venv/bin/ruff check .
.venv/bin/ruff format --check .
```

Тесты проверяют REST, настоящий обмен с MCP-клиентом через STDIO, JSON-RPC через HTTP, маскирование ошибок и мок официального протокола Moodle, календарные повторения и ограничения доступа. Ни один тест не подключает аккаунт TalTech.

## Опциональный SSO для самого HTTP-шлюза

Это проверка **делегированного access token Microsoft Entra v2** для REST и MCP HTTP. Она не авторизует шлюз в Moodle, ÕIS или студенческом портале и не использует имя пользователя или пароль из `.env`. STDIO по-прежнему запускается локальным доверенным клиентом.

1. В разрешённом Entra-тенанте администратор должен зарегистрировать API и выставить версию access token 2, опубликовать делегированный scope `Study.Read` и назначить разрешение отдельному клиентскому приложению. Не надо использовать ID приложений TalTech.
2. Клиент получает токен для `api://<API_CLIENT_ID>/Study.Read` через штатный authorization code + PKCE, с заранее зарегистрированным redirect URI. Вход, согласие и MFA проходят у Microsoft. Шлюз сам не инициирует браузерный login и не хранит refresh token; обновление и обработка MFA относятся к клиенту.
3. Экспортируйте GUID в `TALTECH_ENTRA_TENANT_ID`, `TALTECH_ENTRA_API_CLIENT_ID`, `TALTECH_ENTRA_ALLOWED_CLIENT_ID`, `TALTECH_ENTRA_ALLOWED_USER_OID`. Имя делегированного scope можно поменять через `TALTECH_ENTRA_SCOPE`. Уберите `TALTECH_API_KEY` для режима только Entra; если оба способа явно настроены, принимается любой из них.
4. Передайте access token в `Authorization: Bearer …`. Шлюз проверяет подпись RSA по Microsoft JWKS, issuer, audience, срок действия, tenant, пользователя, клиент и scope. ID-токен, токен для Graph или другого ресурса и токен без OAuth scope не принимаются.

Это не OAuth discovery для произвольных MCP-клиентов: клиенту нужен настроенный Entra-flow или возможность передать уже полученный Bearer. Живая интеграция с TalTech Entra не проверена. [Протокол PKCE](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow) · [Проверка claims](https://learn.microsoft.com/en-us/entra/identity-platform/claims-validation).
