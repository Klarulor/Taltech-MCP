# Вход через Uni-ID для TalTech MCP

> Тестовый проект. Подключайте реальный Uni-ID только если TalTech разрешит именно эту интеграцию. Наличие студенческой учётной записи не означает, что можно зарегистрировать или авторизовать стороннее приложение.

## Что именно авторизуется

Uni-ID через Microsoft Entra может быть способом входа в **наш HTTP-шлюз** при наличии одобренной регистрации приложений. Это не вход в Moodle или ÕIS от имени шлюза. Для Moodle отдельно нужен разрешённый сервисный токен, ÕIS пока читает локальный JSON. Не помещайте пароль Uni-ID, cookies, ID-токен или refresh token в .env.

## Можно ли без участия администратора?

**Да, только если TalTech уже разрешает студенту и регистрацию приложений, и согласие на нужный доступ.** Открой [App registrations](https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade) под Uni-ID и убедись, что выбран каталог TalTech. Если **New registration** доступна по политике и создание такого приложения разрешено правилами университета, можешь зарегистрировать свои API и клиент сам, по шагам ниже. Наличие кнопки не гарантирует, что согласие тоже разрешено. Во время обычного входа Microsoft может показать **Need admin approval**. Если регистрация запрещена или согласие требует администратора, с одного студенческого аккаунта штатно настроить этот вариант нельзя. Никаких чужих Application ID, переноса cookies или ввода пароля в шлюз.

Регистрация в своём Entra-тенанте подходит для теста приложения, но не гарантирует вход учетной записью TalTech: для внешнего приложения всё равно действует политика согласия TalTech. А любой вход в этот шлюз не даёт прав читать Moodle или ÕIS.

[Права обычного пользователя Entra](https://learn.microsoft.com/en-us/entra/fundamentals/users-default-permissions) · [Согласие пользователя и администратора](https://learn.microsoft.com/en-us/entra/identity/enterprise-apps/user-admin-consent-overview)

## 1. Зарегистрировать приложения

1. Проверьте два условия выше. Без саморегистрации или пользовательского согласия остановитесь на синтетических данных либо используйте локальный Bearer-ключ.
2. Если саморегистрация разрешена, зарегистрируйте приложение API для шлюза: **single tenant**, access token **v2**, Application ID URI `api://<API_CLIENT_ID>` и делегированный scope `Study.Read` в **Expose an API**.
3. Зарегистрируйте отдельное клиентское приложение. Для локального публичного клиента выберите разрешённый loopback redirect URI, который реально использует ваш клиент; укажите делегированный доступ к `api://<API_CLIENT_ID>/Study.Read`. Согласие и политики MFA остаются на стороне Microsoft/TalTech. Никаких общих секретов в публичном клиенте.
4. Возьмите GUID тенанта, API, клиента и Object ID вашего пользователя в этом тенанте. Не заменяйте Object ID почтой или номером студента.

## 2. Настроить локальный шлюз

```sh
export TALTECH_ENTRA_TENANT_ID='<tenant-guid>'
export TALTECH_ENTRA_API_CLIENT_ID='<api-app-guid>'
export TALTECH_ENTRA_ALLOWED_CLIENT_ID='<client-app-guid>'
export TALTECH_ENTRA_ALLOWED_USER_OID='<user-object-guid>'
export TALTECH_ENTRA_SCOPE='Study.Read'
unset TALTECH_API_KEY
.venv/bin/taltech-gateway http --port 8765
```

Клиент выполняет **authorization code + PKCE** через официальный Microsoft Entra SDK или свою штатную OAuth-настройку. Страница входа открывается у Microsoft, где ты вводишь данные и проходишь MFA. Клиент передаёт полученный **access token для нашего API** заголовком `Authorization: Bearer …`. Не печатай токен и не сохраняй в Git. Шлюз сам токены не запрашивает и не обновляет; для MCP-клиента нужен режим с передачей Bearer. STDIO использует права локального процесса, не SSO.

## 3. Проверить

- `GET http://127.0.0.1:8765/healthz` должен вернуть 200 без токена.
- `GET /v1/sources` без Bearer должен вернуть 401; с правильным access token — 200.
- ID token, Graph token и токены другого пользователя, клиента или без scope не должны приниматься.
- После этого проверь MCP Streamable HTTP по `http://127.0.0.1:8765/mcp/` с тем же Bearer. Ответ 200 на `/v1/sources` не доказывает доступ к Moodle или ÕIS.

Живой Uni-ID не проверялся: тесты используют синтетические подписанные токены. См. [Uni-ID в справке TalTech](https://taltech.ee/kkk), [PKCE в Microsoft Entra](https://learn.microsoft.com/en-us/entra/identity-platform/v2-oauth2-auth-code-flow) и [проверку claims](https://learn.microsoft.com/en-us/entra/identity-platform/claims-validation).
