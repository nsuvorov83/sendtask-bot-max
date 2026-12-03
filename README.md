# SENDTASK-BOT-MAX

Бот [MAX](https://max.ru), который пересылает сообщения владельца на e-mail — чтобы входящие сообщения можно было разбирать как задачи в почтовом клиенте.

> Промпт для ИИ-агента по развёртыванию проекта — в [AGENTS.md](AGENTS.md): агент сам задаст все вопросы и поднимет бота.

## Содержание

- [Как это работает](#как-это-работает)
- [Стек](#стек)
- [Регистрация бота в MAX](#регистрация-бота-в-max)
- [Состав проекта](#состав-проекта)
- [Требования](#требования)
- [Быстрый старт](#быстрый-старт)
- [Конфигурация (.env)](#конфигурация-env)
- [Эксплуатация](#эксплуатация)
- [Локальная разработка (туннель)](#локальная-разработка-туннель)
- [Диагностика](#диагностика)
- [Безопасность](#безопасность)
- [Ссылки](#ссылки)
- [Лицензия](#лицензия)

## Как это работает

```
MAX (пользователь)  →  MAX Webhooks  →  Caddy (TLS, :443)  →  Flask (бот, :8080)  →  SMTP Yandex  →  почта
        ▲                                                                    │
        └─────────────────── MAX Bot API (ответы) ───────────────────────────┘
```

1. Бот при старте сам подписывается на вебхуки MAX: `POST /subscriptions` с `update_types: ["message_created"]`.
2. MAX присылает события на `CFG_WEBHOOK_URL` (`POST /webhook`).
3. Бот обрабатывает только сообщения от `CFG_OWNER_ID`, остальные игнорирует.
4. Команда `ping` → ответ `pong` (быстрая проверка, что связка жива).
5. Любой текст уходит письмом: тема `[TASK] <текст>` (длиннее 40 символов — укорачивается, полный текст в теле).
6. Пересланные сообщения поддерживаются: если тело пустое, текст берётся из `link.message.text` (forward).
7. Картинки и файлы скачиваются по `payload.url` и прикладываются к письму (MAX отдаёт изображения как WebP).
8. После отправки бот отвечает в MAX «Задача отправлена в Outlook», при ошибке — текстом ошибки.

| Метод | Путь | Назначение |
|---|---|---|
| POST | `/webhook` | приём событий MAX |
| GET | `/health` | healthcheck, `{"status":"ok"}` |

## Стек

| Компонент | Роль |
|---|---|
| Python 3.11 + Flask | приложение: приём вебхуков, сборка писем (~270 строк, весь код в одном файле) |
| requests | вызовы MAX Bot API (подписка, ответы пользователю, скачивание вложений) |
| SMTP_SSL `smtp.yandex.ru:465` | доставка писем (провайдер зашит в `src/sendtask-bot-max.py`) |
| Docker + Docker Compose | два контейнера: бот (`expose: 8080`, наружу не публикуется) и Caddy (`80/443`) |
| [Caddy](https://caddyserver.com/) | reverse proxy и TLS-терминатор: сам выпускает и продлевает сертификаты Let's Encrypt (HTTP-01) |
| [sslip.io](https://sslip.io/) | «домен без DNS»: хост `<IP>.sslip.io` автоматически резолвится в этот IP |
| [MAX Bot API](https://dev.max.ru/docs-api) | вебхуки + отправка сообщений |

### Caddyfile

`Caddyfile` — конфигурация Caddy: какой публичный хост слушать и какие пути на какой внутренний сервис проксировать.

```caddyfile
example.com {
    reverse_proxy /webhook* sendtask-bot-max:8080
    reverse_proxy /health* sendtask-bot-max:8080
}
```

- `example.com` заменяется на ваш хост; он **должен совпадать** с хостом в `CFG_WEBHOOK_URL`, иначе Caddy отдаст 404 или не тот сертификат.
- Для выпуска сертификата Let's Encrypt (HTTP-01) порт 80 должен быть открыт, а A-запись хоста — указывать на сервер.
- `sendtask-bot-max:8080` — DNS-имя сервиса внутри compose-сети, `localhost` здесь не работает.
- Не добавляйте в этот блок catch-all `respond 404`: директива `respond` выполняется раньше `reverse_proxy` и перехватит все запросы.

### Варианты публичного хоста для вебхука

MAX присылает вебхуки только на публичный HTTPS, поэтому нужен хост с валидным сертификатом:

1. **sslip.io** — `https://<IP>.sslip.io/webhook`. DNS настраивать не нужно, хост резолвится в IP сам. Минус: URL привязан к IP — при смене IP меняется и URL.
2. **Свой домен** — A-запись (лучше поддомен, например `max.example.com`) → IP сервера; хост в `Caddyfile` и `CFG_WEBHOOK_URL`.
3. **Cloudflare-прокси** — только режим «DNS only», иначе ACME HTTP-01 не пройдёт; либо DNS-01 через плагин Caddy (требует пересборки образа с плагином).
4. **Локально** — временный туннель, см. [Локальная разработка](#локальная-разработка-туннель).

### Детали сборки

- В образ ставится **российский корневой CA (Минцифры)** ([gu-st.ru](https://gu-st.ru/content/lending/russian_trusted_root_ca_pem.crt)), `REQUESTS_CA_BUNDLE` указывает на системный бандл. Без него запросы к `platform-api2.max.ru` падают с ошибкой TLS.
- `restart: always` у обоих контейнеров + включённый `docker.service` = автозапуск после перезагрузки.
- Данные сертификатов Caddy хранятся в named volume `caddy_data`.

## Регистрация бота в MAX

Платформа ботов MAX ([dev.max.ru](https://dev.max.ru)) доступна юрлицам, ИП и самозанятым. Для личного проекта достаточно оформить **статус самозанятого (НПД)** — отдельной регистрации ИП или юрлица не требуется:

1. Оформите самозанятость через приложение «Мой налог» или на [npd.nalog.ru](https://npd.nalog.ru/) — это единственное «бюрократическое» требование; профиль платформы верифицируется через Госуслуги.
2. Войдите на [dev.max.ru](https://dev.max.ru), создайте бота (инструкция: [создание и модерация чат-бота](https://dev.max.ru/docs/chatbots/bots-create/create)) и получите access token — это `CFG_TOKEN` в `.env`.
3. Ваш числовой ID в MAX — это `CFG_OWNER_ID`. Узнать его можно, написав боту и посмотрев поле `from.id` в событии `message_created`, пришедшем на вебхук.

Подробности о подключении к платформе и создании профиля самозанятого: [dev.max.ru/docs/maxbusiness/connection](https://dev.max.ru/docs/maxbusiness/connection).

## Состав проекта

```
sendtask-bot-max/
├── src/sendtask-bot-max.py   # всё приложение (Flask)
├── Dockerfile                # python:3.11-slim + российский корневой CA + requests/flask
├── docker-compose.yml        # sendtask-bot-max (8080, internal) + caddy (80/443)
├── Caddyfile                 # хост → reverse_proxy /webhook и /health на бота
├── AGENTS.md                 # промпт для ИИ-агента: поднимет бота, задав нужные вопросы
├── LICENSE                   # MIT
├── .env_example              # шаблон конфигурации
└── README.md
```

## Требования

- Docker Engine + плагин `docker compose`.
- Публичный IP (VPS) **или** локальный Docker + туннель для вебхука.
- Открытые порты **80/443** (80 нужен для ACME HTTP-01).
- Исходящий доступ к `platform-api2.max.ru:443` и `smtp.yandex.ru:465`.
- ~1 ГБ диска под образы (`python:3.11-slim` + `caddy:2`).

## Быстрый старт (VPS)

```bash
git clone <repo-url> && cd sendtask-bot-max
cp .env_example .env          # заполнить значениями (таблица ниже), chmod 600 .env
$EDITOR Caddyfile             # заменить example.com на ваш хост
docker compose up -d --build  # первый запуск 1–3 мин: образы, CA, сертификат
```

Проверка:

```bash
curl -sS https://<ваш-хост>/health                  # {"status":"ok"}
docker compose logs --tail=20 sendtask-bot-max      # [INFO] subscribed to webhook: https://...
```

Затем в MAX написать боту `ping` → ответ `pong`; любое сообщение → письмо `[TASK] …` на `CFG_SMTP_TO`.

Смена IP или домена: поправить `Caddyfile` и `CFG_WEBHOOK_URL` синхронно, `docker compose up -d --build` (подписка на вебхук обновляется при каждом старте бота), старые подписки удалить — см. ниже.

## Конфигурация (.env)

```bash
CFG_TOKEN=<токен MAX-бота>
CFG_OWNER_ID=<ваш MAX user_id>
CFG_WEBHOOK_URL=https://<публичный-хост>/webhook
CFG_SMTP_LOGIN=<логин SMTP, без @yandex.ru>
CFG_SMTP_PASS=<пароль приложения SMTP>
CFG_SMTP_FROM=<адрес отправителя>
CFG_SMTP_TO=<адрес получателя задач>
```

| Переменная | Обязательна | Описание |
|---|---|---|
| `CFG_TOKEN` | да | Access token бота MAX (`Authorization` в API) |
| `CFG_OWNER_ID` | да | MAX user_id владельца; сообщения от остальных игнорируются |
| `CFG_WEBHOOK_URL` | да | Публичный HTTPS-URL вида `https://host/webhook`; на него бот подписывается при старте |
| `CFG_SMTP_LOGIN` | да | Логин SMTP (для Яндекса — без домена) |
| `CFG_SMTP_PASS` | да | Пароль приложения, не пароль от почты |
| `CFG_SMTP_FROM` | да | Адрес в поле `From` |
| `CFG_SMTP_TO` | да | Адрес получателя задач |

Если `CFG_WEBHOOK_URL` не задан — бот поднимется, но подписку не сделает и напишет `[WARN] CFG_WEBHOOK_URL is not set`.

## Эксплуатация

```bash
docker compose ps                            # статус
docker compose logs -f --tail=50             # логи обоих сервисов
docker compose restart sendtask-bot-max      # перезапуск (подписка обновится)
docker compose down                          # остановить
```

Логи приложения — stdout Flask: строка на каждый `POST /webhook` и `GET /health`, плюс `[WARN]/[ERROR]` от вложений и подписки.

### Чистка старых подписок MAX

MAX хранит несколько подписок одновременно (например, после переездов с туннелей или смены IP). Недоступные URL мусорят и могут тормозить доставку:

```bash
docker compose exec -T sendtask-bot-max python -c "
import requests, os
H = {'Authorization': os.environ['CFG_TOKEN']}
KEEP = 'https://<ваш-хост>/webhook'
subs = requests.get('https://platform-api2.max.ru/subscriptions', headers=H, timeout=30).json()['subscriptions']
for s in subs:
    if s['url'] == KEEP:
        print('KEEP  ', s['url']); continue
    r = requests.delete('https://platform-api2.max.ru/subscriptions', headers=H,
                        params={'url': s['url']}, timeout=30)
    print('DELETE', s['url'], '->', r.status_code)"
```

## Локальная разработка (туннель)

```bash
docker compose up -d                     # сервисы
ssh -R 80:localhost:8080 nokey@localhost.run   # туннель → URL вида https://xxxx.lhr.life
```

Прописать URL в `.env` (`CFG_WEBHOOK_URL=https://xxxx.lhr.life/webhook`) и `docker compose restart sendtask-bot-max`. Туннель выдаёт новый адрес при каждом запуске — `.env` обновлять и старую подписку удалять.

## Диагностика

| Симптом | Причина / что делать |
|---|---|
| Все эндпоинты отдают 404, сертификат валиден | Catch-all `respond` в `Caddyfile` перехватывает запросы — убрать, `docker compose exec caddy caddy reload --config /etc/caddy/Caddyfile` |
| `failed to subscribe webhook` | Хост из `CFG_WEBHOOK_URL` не резолвится в этот сервер, нет TLS или бот стартовал раньше Caddy. Проверить `curl https://host/health`, перезапустить бота |
| Caddy: `challenge failed` / `no such host` | A-запись домена не на этот IP либо домен за Cloudflare-прокси. Использовать sslip.io или «DNS only» |
| Caddy: `address already in use` на 80/443 | Порт занят другим сервисом: `sudo ss -ltnp \| grep -E ':80 \|:443 '` |
| `SSL: CERTIFICATE_VERIFY_FAILED` к `platform-api2.max.ru` | Не собрался слой с российским CA: `docker compose build --no-cache` |
| Письма не приходят, бот отвечает «ошибка: …» | Неверный пароль приложения SMTP (нужен именно пароль приложения) или `CFG_SMTP_FROM` не совпадает с логином Яндекса |
| Бот молчит на сообщения | `CFG_OWNER_ID` не совпадает с вашим MAX user_id; либо висят мёртвые подписки — почистить |
| Вложения не приходят | В логах `[WARN] attachment has no download url` или `[ERROR] failed to download attachment` |
| Вебхук отвечает 200, но ничего не происходит | Событие не `message_created` либо отправитель не владелец — штатное поведение |

## Безопасность

- `.env` содержит токен бота и пароль приложения почты: права `600`, в git не коммитить (`.gitignore` уже это делает).
- Бот обрабатывает только сообщения `CFG_OWNER_ID`; вебхук не проверяет подпись запроса — эндпоинт стоит держать на неочевидном пути, если это критично.
- Наружу открыты только 80/443. Порт бота 8080 доступен лишь внутри compose-сети.
- Пароль приложения Яндекса можно отозвать в настройках аккаунта, не меняя основной пароль.

## Ссылки

- MAX Bot API: [dev.max.ru/docs-api](https://dev.max.ru/docs-api)
- Вебхуки MAX: [dev.max.ru/docs/chatbots/bots-coding/prepare](https://dev.max.ru/docs/chatbots/bots-coding/prepare)
- Регистрация бота и профиль самозанятого: [dev.max.ru/docs/maxbusiness/connection](https://dev.max.ru/docs/maxbusiness/connection)
- Caddy: [caddyserver.com/docs](https://caddyserver.com/docs/)
- sslip.io: [sslip.io](https://sslip.io/)

## Лицензия

Проект распространяется под лицензией [MIT](LICENSE) — использование, модификация и коммерческое использование разрешены при сохранении уведомления об авторских правах.
