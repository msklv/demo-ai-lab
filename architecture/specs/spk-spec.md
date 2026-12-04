# Спецификация установки Speakr (транскрибация аудио и видео)

> **Версия:** v1.9 (2026-12-01) · **Статус:** **развёрнуто 2026-10-28 (Argo CD, ns `spk`); S1–S5 сняты
> (SSO-цикл проверен, транскрибация пройдена), S6 — снята для LAN-сцены; R-S9 (лимиты загрузки) закрыт
> решением 01.12: файлов 100+ МБ в кейсе нет, дефолтных лимитов Higress хватает; образ
> `0.10.18-alpha-lite` (v1.5), тексты — внешняя `deepseek-flash` через
> `llm-svc.` (v1.6), страж — `0.6B` под неизменным ID `Qwen3Guard-Gen-4B` (v1.7)**
> **Цель:** шаг 2 демо — загрузка записи → транскрипт с таймкодами → саммари. ASR — существующая модель
> `whisper-turbo` в GPUStack (на 5070 Ti); тексты (саммари, заголовки) — внешняя `deepseek-flash` через
> `llm-svc.demo-ai-lab.ru` (DLP + страж fail-closed, ADR-0008), с 2026-11-02; вход — Keycloak (SSO).
> **Внешнее имя:** `spk.demo-ai-lab.ru` (LAN — split-DNS на `.230`, снаружи — внешняя VM).
> **Механизм развёртывания:** Argo CD, каталог `gitops/apps/spk` с plain-манифестами (официального
> Helm-чарта у проекта нет); секреты — `Secret` в кластере, значения вне git.

Стиль-образцы: `architecture/specs/k8s-install-spec.md` (F\*), `architecture/specs/external-access-spec.md` (E\*),
`architecture/specs/keycloak-spec.md` (K\*), `architecture/specs/gpustack-spec.md` (G\*). Эта спека занимает букву **S**.

## 1. Что ставим и где (решения)

| Параметр | Решение | Обоснование |
|---|---|---|
| Проект | **`murtaza-nasir/speakr`** (Docker Hub `learnedmachine/speakr`), AGPL-3.0, последний коммит 27.10.2026 | единственный self-hosted «Speakr» с веб-UI и сменными ASR-коннекторами; `learnedmachine` — авторский Docker Hub-аккаунт того же проекта |
| Образ | `docker.io/learnedmachine/speakr:0.10.18-alpha-lite` — индекс `sha256:2ec981e6fe7d99632b2d59620326ebf988c4b19fb16de93c66e7f9274318055f`, amd64 `sha256:f87385b07b6c3be3ae087b9b2a6f49e424efe17455d143e215a82ee559215bb2`, ≈ **333 MiB** | registry API + hub API (2026-11-02). `-lite` без PyTorch: теряется только semantic search в Inquire Mode, полный образ тянет 6,7 GiB на канале 2–5 МБ/с |
| Почему не `latest` | `latest` = `0.10.18-alpha` (индекс `sha256:cbeb16fe1a6e46b75e1fa68e367b12e524493e2d30ca79ed74ded4e91353b67e`), но это полный образ на 6,7 GiB; стабильных тегов новее 0.8 нет — `-alpha` единственная живая ветка | registry API; риск R-S1 |
| Namespace | `spk` (создаёт ApplicationSet `apps`) | изоляция, TLS-секрет в своём ns |
| Реплики | **1**, без исключений | SQLite single-writer; очередь задач — потоки процесса; `entrypoint` делает `db.create_all()`+ALTER'ы |
| Контейнеры | **1** (`speakr`): Flask 3.1.3 + gunicorn `gthread` `--workers 3 --threads 8 --timeout 600`, порт **8899**; `ffmpeg`/`ffprobe` внутри образа | Dockerfile `CMD`/`EXPOSE`; отдельного воркера/брокера нет (`job_queue.py` — `threading.Thread`) |
| Состояние | PVC **20Gi** `longhorn` RWO → `/data`: `instance/transcriptions.db` (SQLite), `instance/` (SECRET_KEY), `uploads/` | mp3 128k ≈56 МБ/час речи; 20 GiB на старт достаточно (расчёт, не замер) |
| БД | SQLite (`SQLALCHEMY_DATABASE_URI` не задаём) | Postgres поддерживается (`psycopg2` в образе), но для одного админа избыточен; путь миграции — §7 |
| Redis / S3 | не ставим: `RATELIMIT_STORAGE_URI` пусто, `FILE_STORAGE_BACKEND=local` | Redis нужен только для точных rate-limit, S3 — только для объектного хранилища |
| ASR-бэкенд | GPUStack: `TRANSCRIPTION_CONNECTOR=openai_whisper`, `TRANSCRIPTION_BASE_URL=https://api.demo-ai-lab.ru/v1`, `TRANSCRIPTION_API_KEY` (Secret), `TRANSCRIPTION_MODEL=whisper-turbo` | **не `asr_endpoint`**: тот коннектор постит multipart на `{ASR_BASE_URL}/asr` (формат whisper-asr-webservice), а у GPUStack — OpenAI-совместимый `/v1/audio/transcriptions` |
| Диаризация | **не поддерживается** выбранным коннектором (нет спикеров, только таймкоды) | `openai_whisper` capabilities: chunking/timestamps/language/hotwords/initial_prompt; спикеры только у `asr_endpoint` (WhisperX) или облачных |
| Тексты (саммари, заголовки, Inquire) | **внешняя модель через `llm-svc.`** (решение владельца 2026-11-02): `TEXT_MODEL_BASE_URL=https://llm-svc.demo-ai-lab.ru/v1`, `TEXT_MODEL_API_KEY` = статический ключ `llm-svc` (Secret, вне git), `TEXT_MODEL_NAME=deepseek-flash`. Speakr (OpenAI SDK) шлёт его как `Authorization: Bearer` — на `llm-svc.` это отдельный consumer `llm-svc-bearer` (см. `llm-proxy-spec.md` §P5) | без них транскрипт работает, саммари падает. Маршрут fail-closed (ADR-0008 п.2): пока страж не поднят, `llm-svc` отвечает `503` — это ожидаемое поведение, а не ошибка клиента. Раньше саммари считала модель GPUStack на 5070 Ti |
| Страж внешнего маршрута | **целевая настройка 2026-11-02 (веб-интерфейс GPUStack/Higress): внешний ID стража — `Qwen3Guard-Gen-4B` (не меняется), исполнитель — `Qwen3Guard-Gen-0.6B`** | одна 5070 Ti = 15.93 GiB: `4B` держит 12.74 GiB и не уживается с ASR (проверено 02.11: `whisper-turbo` → `replicas=0`, транскрибация `404`); `0.6B` ≈1.4 GiB + `whisper-turbo` ≈2.3 GiB = ≈3.7 GiB. По ID `Qwen3Guard-Gen-4B` работают два маршрута Higress (`ai-route-route-4.internal` + `ai-route-route-4.fallback.internal`), поэтому плагин `llm-qwen-guard` и потребители при смене версии стража не перенастраиваются; модель `Qwen3Guard-Gen-4B` в GPUStack держим остановленной как резерв |
| Кодеки и бюджеты LLM | `AUDIO_UNSUPPORTED_CODECS=aac` (aac конвертируется в mp3 **до** отправки), `TITLE_MAX_TOKENS=4000`, `SUMMARY_MAX_TOKENS=32000`, `EVENT_MAX_TOKENS=8000` | GPUStack/vox-box не принимает контейнер `audio/aac` — отвечает телом `{"status_code":400,"detail":"Unsupported file format: audio/aac"}` **при HTTP 200**, из-за чего Speakr видел «200 без текста» и валил запись в FAILED; дефолтные `max_tokens` (5000/3000) больше контекста модели → 400 на заголовке и саммари |
| SSO | `ENABLE_SSO=true`, `SSO_DISCOVERY_URL=https://auth.demo-ai-lab.ru/realms/dev/.well-known/openid-configuration`, `SSO_CLIENT_ID=spk`, `SSO_REDIRECT_URI=https://spk.demo-ai-lab.ru/auth/sso/callback`, `SSO_AUTO_REGISTER=true`, `SSO_DISABLE_PASSWORD_LOGIN=true` (с 2026-11-30) | Authlib 1.6.x в образе; callback в коде `/auth/sso/callback`. При `true` форма пароля **скрыта**: на `/login` видна только кнопка Keycloak, а парольная форма остаётся за ссылкой «admin login» и принимается **только у администратора** (код: `if password_login_disabled and not user.is_admin` → отказ). Полностью убрать админский вход приложение не умеет — это его граница, не наша настройка. До 30.11 стояло `false`: форма была основной |
| Регистрация | `ALLOW_REGISTRATION=false` | в коде дефолт `true` (`auth.py`) — за периметром это открытая саморегистрация |
| Ingress | `Ingress` класс `higress` + `Certificate spk-demo-tls` (ClusterIssuer `letsencrypt-wildcard`) в ns `spk` | правило E-серии; ingress-настройки чарта нет — пишем сами |
| Пробы | `livenessProbe`/`readinessProbe` **TCP 8899** | эндпоинта `/health` нет, `GET /` → 302; TCP-проба безопаснее httpGet по редиректу |
| Ресурсы | requests `250m/512Mi`, limits `2/4Gi` | доки: min 4 GB RAM, рекомендуют 8 GB; `-lite` без torch (ожидаемо 1,5–2 GiB RSS, **не замерено**); на 03 свободно ≈9,3 GiB |
| Размещение | `nodeAffinity.preferred` → `demo-ai-lab/role=ingress` (02/03), anti-affinity к себе preferred | одна реплика + RWO: жёсткий пин даёт `Pending` при потере узла |
| Размер загрузки | системная настройка БД `max_file_size_mb` (дефолт **250**) → `MAX_CONTENT_LENGTH` | в ENV не задаётся; меняется в админке; для видео в audio-only ×4 |
| Секреты | `Secret spk-secrets`: `SECRET_KEY`, `TRANSCRIPTION_API_KEY`, `TEXT_MODEL_API_KEY`, `ADMIN_PASSWORD`; `Secret spk-oidc` — клиент SSO | в git только имена |

## 2. Предпосылки — проверено 2026-10-28

```bash
export KUBECONFIG=~/.kube/demo-ai-lab.conf
# стендовые проверки — references/service-spec-authoring.md §1
dig +short @192.168.10.1 spk.demo-ai-lab.ru
skopeo inspect docker://docker.io/learnedmachine/speakr:0.10.16-alpha-lite --override-arch amd64
```

| Факт | Значение (замер) |
|---|---|
| Стенд | SC `longhorn` (default, r=2), ingressclass `higress`, VIP `.230`, DNS-wildcard — `references/service-spec-authoring.md` §1; RAM нод 02/03 — `architecture/ARCHITECTURE.md` §5 (роль `ingress`, ≈11 GiB свободно после control-plane) |
| DNS | `spk.demo-ai-lab.ru`: LAN → `192.168.10.230`, снаружи → адрес внешней VM (отдельная запись не нужна) |
| Keycloak | issuer `https://auth.demo-ai-lab.ru/realms/dev`; клиента `spk` ещё нет — создаётся сидом |
| GPUStack | `whisper-turbo` (`faster-whisper` int8 через vox-box) 2 294 MiB на 5070 Ti; резидент переключается по кейсам; `/v1/*` без ключа → **401** |
| Чарт | официального нет: в репозитории только `Dockerfile`, `config/docker-compose.example.yml`, `deployment/setup.sh`; в Artifact Hub пакета `speakr` нет |
| Образ | `-lite` 332 MiB (amd64), `-alpha` 3303 MiB; `latest` == `0.10.16-alpha` |

**Предусловие:** ключ модели GPUStack (O1 в `architecture/specs/owu-spec.md`) — он же нужен здесь для `TRANSCRIPTION_API_KEY`
и `TEXT_MODEL_API_KEY`; без ключа загрузка падает на `401` от GPUStack.

## 3. Секреты и приватные файлы

| Файл | Что внутри | Кто читает |
|---|---|---|
| `spk-admin.local.md` (0600, gitignored) | `SECRET_KEY`, bootstrap `ADMIN_USERNAME/ADMIN_PASSWORD`, ссылка на ключ GPUStack | агент, человек |
| `keycloak-clients.local.md` | `spk` client secret | сид, Keycloak |
| `gpustack-admin.local.md` | ключ модели (`TRANSCRIPTION_API_KEY` = `TEXT_MODEL_API_KEY`) | агент, человек |

- `SECRET_KEY` обязателен и постоянен: если не задать, приложение сгенерит его и положит в `/data/instance`
  (тогда том обязателен, иначе все сессии разлогинятся при рестарте).
- `ADMIN_USERNAME/ADMIN_EMAIL/ADMIN_PASSWORD` — bootstrap-админ в entrypoint: после первого входа
  сменить пароль и убрать `ADMIN_PASSWORD` из манифеста (оставить в приватном файле).
- В git — только `secretKeyRef`; проверка гигиены — `git check-ignore -v spk-admin.local.md` + пре-коммит grep.

## 4. Развёртывание

Состав `gitops/apps/spk/`:

| Файл | Что | Sync-wave |
|---|---|---|
| `10-pvc.yaml` | `PersistentVolumeClaim data` 20Gi `longhorn` RWO | 0 |
| `20-deployment.yaml` | `Deployment speakr` (replicas 1), `strategy: Recreate`, `env`/`envFrom`, `resources`, TCP-пробы, `volumeMounts /data` | 0 |
| `30-service.yaml` | `Service speakr` ClusterIP → 8899 | 0 |
| `40-ingress.yaml` | `Certificate spk-demo-tls` + `Ingress` → `speakr:8899` | 0 |

Ключевые фрагменты (почему именно так):

```yaml
strategy: { type: Recreate }          # RWO-том + SQLite: второй под не должен подняться рядом
containers:
  - name: speakr
    image: docker.io/learnedmachine/speakr:0.10.18-alpha-lite
    ports: [{ containerPort: 8899, name: http }]
    env:
      - { name: ALLOW_REGISTRATION,   value: "false" }          # в коде дефолт true
      - { name: TRANSCRIPTION_CONNECTOR, value: openai_whisper }
      - { name: TRANSCRIPTION_BASE_URL,  value: "https://api.demo-ai-lab.ru/v1" }
      - { name: TRANSCRIPTION_MODEL,     value: whisper-turbo }
      - { name: TEXT_MODEL_BASE_URL,     value: "https://llm-svc.demo-ai-lab.ru/v1" }   # внешняя, за Higress
      - { name: TEXT_MODEL_NAME,         value: deepseek-flash }
      - { name: ENABLE_SSO,              value: "true" }
      - { name: SSO_PROVIDER_NAME,       value: Keycloak }
      - { name: SSO_DISCOVERY_URL,       value: "https://auth.demo-ai-lab.ru/realms/dev/.well-known/openid-configuration" }
      - { name: SSO_REDIRECT_URI,        value: "https://spk.demo-ai-lab.ru/auth/sso/callback" }
      - { name: SSO_AUTO_REGISTER,       value: "true" }
      - { name: SSO_DISABLE_PASSWORD_LOGIN, value: "false" }   # аварийный локальный вход
      - { name: SESSION_COOKIE_SECURE,   value: "true" }
      - { name: TRUSTED_PROXY_HOPS,      value: "1" }           # один прокси перед app — Higress
    envFrom:
      - secretRef: { name: spk-secrets }                        # SECRET_KEY, *_API_KEY, ADMIN_*
      - secretRef: { name: spk-oidc }                           # SSO_CLIENT_ID, SSO_CLIENT_SECRET
    volumeMounts: [{ name: data, mountPath: /data }]
    livenessProbe:  { tcpSocket: { port: http }, initialDelaySeconds: 30, periodSeconds: 20 }
    readinessProbe: { tcpSocket: { port: http }, initialDelaySeconds: 10, periodSeconds: 10 }
    resources:
      requests: { cpu: 250m, memory: 512Mi }
      limits:   { cpu: "2",  memory: 4Gi }
```

- Образ работает **от root** (в Dockerfile нет `USER`) и сам делает `chmod 755` на `/data` — не задавать
  произвольный `runAsUser` без проверки прав на том.
- `TRUSTED_PROXY_HOPS` = **1**: перед приложением один прокси — Higress (envoy), он сам дописывает
  `X-Forwarded-For`. При 2 ProxyFix срезает лишний хоп, `remote_addr` остаётся адресом пода Higress
  (наблюдалось `10.0.0.88`), и rate-limit `10 per minute` на `/auth/sso/login` считается на всех
  клиентов сразу → после десятка попыток вход отбивается `429` (проверено 28.10.2026: с hops=1 в
  логе `ratelimit ... (192.168.10.200) exceeded`). Обратная сторона: на внешнем пути (CF → туннель →
  haproxy → hop → Higress) в лимите окажется IP последнего прокси — уточняется в S6.
- Ингресс: аннотаций тела/таймаутов не добавляем (решение 01.12, R-S9) — для файлов демо (единицы МБ)
  дефолтных лимитов Higress хватает, запас под 250 МБ не нужен.

## 5. Конфигурация домена (Keycloak)

| Параметр клиента | Значение |
|---|---|
| clientId | `spk` |
| тип | confidential, standard flow |
| redirect URI | `https://spk.demo-ai-lab.ru/auth/sso/callback` |
| web origins | `https://spk.demo-ai-lab.ru` |
| обязательный claim | `email_verified=true` (иначе `SSO_REQUIRE_VERIFIED_EMAIL=true` режет вход) |

Сидинг — `scripts/keycloak_seed.py` (идемпотентный upsert). Пользователь `admin-test@demo-ai-lab.ru`
входит как SSO-админ. `SSO_DISABLE_PASSWORD_LOGIN=true` (решение владельца 2026-11-30): на `/login`
только кнопка Keycloak, парольная форма скрыта. Запасной вход де-факто остался — но лишь для
**администратора** и через скрытую ссылку «admin login» (не-админам при `true` вход по паролю
отклоняется с `passwordLoginDisabled`).

## 6. Фазы и приёмка

### S1. Предусловие: ключ GPUStack и живой ASR

```bash
KEY=$(awk -F': ' '/^model-key: /{print $2}' gpustack-admin.local.md)
curl -s -H "Authorization: Bearer $KEY" https://api.demo-ai-lab.ru/v1/models | grep -c whisper-turbo
```
Приёмка: `1` (модель видна по ключу).

### S2. Каркас в git и секреты

`gitops/apps/spk` (PVC/Deployment/Service/Ingress) + `Secret spk-secrets`, `spk-oidc`.
Приёмка: `kubectl -n argocd get app spk` → `Synced`; `kubectl -n spk get secret spk-secrets spk-oidc`.

### S3. Установка и health

```bash
kubectl -n spk get pods,pvc,svc
kubectl -n spk rollout status deploy/speakr --timeout=300s
kubectl -n spk exec deploy/speakr -- python -c "import sqlite3;print(sqlite3.connect('/data/instance/transcriptions.db').execute('select count(*) from users').fetchone())"
```
Приёмка: под `1/1`, PVC `Bound`, таблица `users` существует, рестартов 0.

### S4. SSO

Вход через Keycloak → `/auth/sso/callback` → пользователь создан (`source=SSO`).
Приёмка: вход `admin-test@` и `user-test@`; `ALLOW_REGISTRATION=false` проверен — формы регистрации нет;
форма пароля скрыта, вход только через Keycloak; ссылка «admin login» открывает форму лишь админу.

### S5. Транскрибация (ядро приёмки)

Загрузка записи 5–10 минут через UI → дождаться транскрипта. Приёмка:

```bash
kubectl -n gpustack exec gpustack-server-0 -- bash -lc 'export PGPASSWORD=$(cat /var/lib/gpustack/postgres_root_pass); psql -h 127.0.0.1 -U root -d gpustack -tA -c "select name,state from model_instances;"'
```
- в GPUStack-логе модели видны запросы `/v1/audio/transcriptions`;
- транскрипт содержит таймкоды, время обработки и точность фиксируются замером (для репетиции);
- саммари строится (внешняя модель через `llm-svc.`) — либо явно фиксируется, что `TEXT_MODEL_*` не настроены.

### S6. Публикация и путь

```bash
curl -s -o /dev/null -w '%{http_code}\n' --resolve spk.demo-ai-lab.ru:443:192.168.10.230 https://spk.demo-ai-lab.ru/
curl -s -o /dev/null -w '%{http_code}\n' --max-time 10 https://spk.demo-ai-lab.ru/     # снаружи
```
Приёмка: LAN `200` (после редиректа на `/login`), серт `CN=spk.demo-ai-lab.ru`. Edge-часть (`200` снаружи)
не проверяется, пока внешний вход закрыт (`ADR-0004` п.7). Файлов 100+ МБ в кейсе нет: на сцене 1–3 мин mp3,
дефолтных лимитов Higress хватает (решение владельца 01.12).

## 7. Операции

| Задача | Как |
|---|---|
| Health | `kubectl -n spk get pods`; TCP 8899; `scripts/k8s_health.py --brief` |
| Бэкап | `kubectl -n spk scale deploy/speakr --replicas=0` → снапшот Longhorn тома → `scale 1` (SQLite: копия только на остановленном) |
| Апгрейд | поднять тег в манифесте (`0.10.x-alpha-lite`) → `Sync`; проверить миграции `init_db.py` в логе, при провале — откат тега |
| Переезд на Postgres | `SQLALCHEMY_DATABASE_URI=postgresql://…` + отдельный под PG; миграции данных между БД нет — только при пустой базе |
| Ротация ключа GPUStack | обновить `Secret spk-secrets` → `rollout restart` |
| Ротация `SECRET_KEY` | разлогинивает всех |
| Лимит размера файла | админка → `max_file_size_mb` (дефолт 250); `MAX_CONTENT_LENGTH` пересчитывается на старте |

## 8. Риски

| ID | Риск | Что делаем |
|---|---|---|
| **R-S1** | Только `-alpha`-теги: `0.10.18-alpha` — не стабильный релиз | фиксируем точный тег + digest, апгрейд только осознанно; откат = предыдущий тег (`0.10.16-alpha-lite`) |
| **R-S2** | `-lite` без PyTorch: нет semantic search в Inquire Mode | принято: Inquire не показываем; при необходимости — полный образ (3,3 GiB, канал) |
| **R-S3** | SQLite + RWO: один под, `Recreate`; при потере узла простой до переаттача | RTO 1–3 мин, репетиция; в сценарии шага 2 spk — не первый слайд |
| **R-S4** | `gunicorn --timeout 600`: загрузка/обработка дольше 10 минут рвётся на уровне приложения | лить готовые файлы; очередь внутри приложения уже принятого файла не страдает; большие записи резать |
| **R-S5** | `ALLOW_REGISTRATION` по умолчанию `true` | явный `false` + проверка в S4 |
| **R-S10** | Keycloak недоступен → рядовой пользователь войти не может; запасной путь — только скрытая форма «admin login» с паролем администратора (`SSO_DISABLE_PASSWORD_LOGIN=true` режет не-админов) | принято владельцем 2026-11-30; Keycloak ×2 реплики + `jdbc-ping`. Пароль админа — в `spk-admin.local.md`, не в git |
| **R-S6** | `SSO_REQUIRE_VERIFIED_EMAIL=true` и Keycloak без `email_verified` → вход режется | проверить claim в токене при S4; при необходимости — пользователям выставить verified в Keycloak |
| **R-S7** | Диаризации нет: расшифровка «кто говорил» недоступна | зафиксировано в §1; при требовании — отдельный контейнер WhisperX ASR (второй потребитель VRAM, вне бюджета ADR-0007) |
| **R-S8** | Образ от root, старый Flask-стек, AGPL-3.0 | только внутри стенда, наружу — публичный сервис без админ-функций; лицензия не используется в продукте |
| **R-S9** | Лимиты загрузки/таймауты Higress для 250 МБ файлов | **закрыт 01.12 (решение владельца):** для демо лимитов достаточно — на сцене 1–3 мин mp3; запись 100+ МБ не заявляем и не проверяем, аннотации ингресса не добавляем |

## 9. Что забывают в таких спеках (и что решено здесь)

| Пункт | Решение |
|---|---|
| Коннектор ASR | `openai_whisper` (а не `asr_endpoint`, который стучится в `/asr`) |
| Ключ `SECRET_KEY` | постоянный, иначе сессии теряются при рестарте |
| Пробы | `/health` нет — TCP-проба |
| Регистрация | выключена явно |
| Диаризация | отсутствует осознанно, записано в §1/§8 |
| Бэкап SQLite | только при остановленной реплике |

Открытые вопросы:

1. **Диаризация:** нужна ли на демо (тогда отдельный WhisperX-контейнер и второй ASR — VRAM не из
   бюджета ADR-0007) или достаточно транскрипта. *(Рекомендация: без диаризации.)*
2. **Хранение аудио:** оставлять исходники в `/data/uploads` (растёт том) или архивировать после
   транскрипции. *(Рекомендация: оставлять, 20 GiB хватает на демо.)*

## 10. Связанные документы и история версий

- `architecture/endpoints.md` — адрес `spk`, SSO.
- `architecture/specs/gpustack-spec.md` — ASR-модель `whisper-turbo`, ключи API.
- `architecture/specs/keycloak-spec.md` — клиент `spk`, сид.
- `architecture/ARCHITECTURE.md` §5 — RAM-бюджет размещения (Speakr ≈2 GiB на 03; `whisper-turbo` — VRAM 5070 Ti, не RAM узла).

| Версия | Дата | Что |
|---|---|---|
| v1.9 | 2026-12-01 | **R-S9 закрыт решением владельца: лимитов для демо достаточно.** Сценарий — 1–3 мин mp3 (единицы МБ), записи 100+ МБ в кейсе нет; аннотации тела/таймаутов на Ingress не добавляются, проверка «100+ МБ через edge» из приёмки S6 снята. S6 закрыта для LAN-сцены; edge-часть не проверяется, пока внешний вход закрыт (`ADR-0004` п.7). Кейс 03 блокеров не имеет (`cases/README.md`) |
| v1.8 | 2026-11-02 | **Сквозной прогон кейса 03 пройден.** Запись 6 (m4a, 52 КБ, синтезированная речь): транскрибация `whisper-turbo` 85 симв., саммари 2406 симв. и заголовок «Бюджет на видеокарты и сроки поставки» — внешней `deepseek-flash` через `llm-svc`, `COMPLETED` за 16.6 с; в access-логе шлюза два `POST /v1/chat/completions` → `200`, `model=deepseek-flash`, `upstream=deepseek.dns`. Блокером был **ключ доступа**: Speakr (OpenAI SDK) шлёт `TEXT_MODEL_API_KEY` как `Authorization: Bearer`, а `key-auth` принимал только `x-api-key` → `401 Request denied by Key Auth check`; добавлен второй консьюмер `llm-svc-bearer` (credential `Bearer <ключ>`, `keys: [x-api-key, authorization]`) — проверено: `x-api-key` → 200, `Bearer` → 200, без ключа → 401. Ключ у Speakr совпадает с `llm.local.md`/Secret (sha `fa808f6a…`). Учёт токенов: reasoning `deepseek-flash` списывается из `max_tokens` — при `max_tokens: 200` контент пустой (все 200 ушли в reasoning), поэтому бюджеты подняты 02.11 в два шага: `TITLE 1000→4000`, `SUMMARY 2500→32000`, `EVENT 1500→8000` (запись 7 получила `out_tok=2500` ровно в лимит и `[Summary not generated]`; запись 8 на 3874 симв. саммари потратила `out_tok=4452`, из них 3328 reasoning — при внешней модели (выход до 384K) запас берём с большим коэффициентом) |
| v1.7 | 2026-11-02 | **Страж: целевая настройка (сделана в веб-интерфейсе GPUStack/Higress).** Внешний ID модели стража — `Qwen3Guard-Gen-4B`, он не меняется; исполнитель — `Qwen3Guard-Gen-0.6B` (`replicas=1`, ≈1.4 GiB), а `Qwen3Guard-Gen-4B` (страж кейсов 02/05/06, ≈12.7 GiB) в этом режиме остановлена. На один ID работают два маршрута Higress — `ai-route-route-4.internal` и `ai-route-route-4.fallback.internal` (оба `exact-match-header-x-higress-llm-model: Qwen3Guard-Gen-4B`, `destination: 100% model-4-32.static:80`), ключ `guard` пускает обе версии. Следствие для кейса: `whisper-turbo` и страж живут на одной карте (≈3.7 GiB), саммари через `llm-svc` работает, плагин и Speakr при смене версии стража не перенастраиваются. Проверено: прямой вызов `model: Qwen3Guard-Gen-4B` → `200` за 0.12 с (`model` в ответе `Qwen3Guard-Gen-0.6B`), `llm-svc` + `deepseek-flash` → `200` за 1.76 с |
| v1.6 | 2026-11-02 | **Тексты переведены на внешнюю модель через `llm-svc.`** (решение владельца): `TEXT_MODEL_BASE_URL=https://llm-svc.demo-ai-lab.ru/v1`, `TEXT_MODEL_NAME=deepseek-flash`, `TEXT_MODEL_API_KEY` = статический ключ `llm-svc` (обновлён в Secret `spk-secrets`, в git только имя). ASR остаётся on-prem (`whisper-turbo`): наружу уходит **только текст транскрипта**, уже после DLP-маскирования; страж на внешнем маршруте fail-closed (ADR-0008 п.2) — пока `Qwen3Guard-Gen-4B` не поднят, `llm-svc` отвечает `503 content_guard_unavailable`, это ожидаемо. Следствия: саммари/заголовки больше не занимают VRAM (на карте освобождается место под ASR/2-й ASR), но появляется внешняя зависимость (DeepSeek + страж) — деградация демо-кейса: при лежащем маршруте саммари падает, транскрипт остаётся. Откат на локальную модель теперь невозможен: откат — только остановка кейса, `llm-svc.` без стража отдаёт `503` |
| v1.5 | 2026-11-02 | **Образ `0.10.16-alpha-lite` → `0.10.18-alpha-lite`** (решение владельца). Причины: в 0.10.17 — Authlib 1.6.12 → 1.9.1 (7 advisory от 27.10, среди них подделка подписи ID-token и обход nonce; SSO-вход в Speakr идёт через Authlib), фикс SSO и «Link account» по правилу `form-action` дефолтного CSP (#496), `?token=` только GET/HEAD, `/api/config` и `/api/system/info` требуют входа; в 0.10.18 — лок входа после 5 неверных паролей на пару «аккаунт + адрес» (`login_max_failed_attempts`/`login_lockout_minutes`, 15 мин, SSO не затрагивается), фикс чата на incognito-записях и сохранение incognito при перезагрузке, `/api/v1/openapi.json` по scoped-токену отдаёт только разрешённые операции (у Open WebUI список инструментов станет короче — by design). Пины: индекс `sha256:2ec981e6…`, amd64 `sha256:f87385b0…`, 333 MiB (registry API + hub API). На старте создаются таблица `login_failure` и две настройки, данные не меняются. `TRUSTED_PROXY_HOPS=1` остаётся (мы за Higress); опционально новый `TRUSTED_PROXIES` с подсетями VIP/туннеля. Откат — вернуть тег `0.10.16-alpha-lite` |
| v1.4 | 2026-10-28 | **Транскрибация `.aac` и бюджеты LLM**. Диагноз живьём: тот же файл с `mime=audio/aac` → GPUStack отдаёт `200` с телом `{"status_code":400,"detail":"Unsupported file format: audio/aac"}`, транскрипт пустой → FAILED; те же байты как `audio/mp4` (`.m4a`) и как `audio/mpeg` (mp3) → текст есть. Лечение на стороне приложения: `AUDIO_UNSUPPORTED_CODECS=aac` (конвертация в mp3). Второй блокер после успешной транскрибации: `TITLE_MAX_TOKENS=5000`/`SUMMARY_MAX_TOKENS=3000` > ctx модели (было 4096) → `400 ... cannot be greater than max_model_len`, запись FAILED; выставлены 1000/2500/1500, в GPUStack ctx поднят до 8192. Приёмка: запись 1 (24 мин, aac) — `COMPLETED`, 14 835 символов транскрипта, 4 463 символа саммари, 55 с обработки |
| v1.6 | 2026-11-30 | **Парольный вход отключён** (решение владельца): `SSO_DISABLE_PASSWORD_LOGIN` false → **true**, единственный вход — Keycloak; цена — R-S10. Отменяет v1.3 |
| v1.3 | 2026-10-28 | **Локальный вход по паролю включён как запасной** (решение владельца): `SSO_DISABLE_PASSWORD_LOGIN` true → **false**. Проверено живьём: при true форма `/login` отключена и единственный путь — Keycloak; при false вход `admin@demo-ai-lab.ru` + пароль из `spk-admin.local.md` даёт 302 → `/` и дашборд (200), SSO-вход при этом продолжает работать. Поле логина — **`email`** (не `username`). |
| v1.2 | 2026-10-28 | **`TRUSTED_PROXY_HOPS` 2 → 1**: вход «не проходил по 10 раз» — при двух хопах ProxyFix оставлял `remote_addr` = адрес пода Higress, flask-limiter держал ОДНО ведро `10 per 1 minute` на `/auth/sso/login` для всех клиентов, после чего отдавал `429`. Проверка после правки: 10×`302`, затем `429` с `192.168.10.200` (реальный IP); полный SSO-цикл `user-test` и `admin-test` → `/auth/sso/callback` → `https://spk.demo-ai-lab.ru/` 200 |
| v1.1 | 2026-10-28 | **Развёрнуто через Argo CD** (`gitops/apps/spk`, Application `spk` — Synced/Healthy): S1 — ключ модели `demo-step2` (общий с `owu`) доступен из пода (`/v1/models` → 200); S2 — Secrets `spk-secrets`/`spk-oidc` созданы до синка, клиент Keycloak `spk` заведён сидом, `redirectUris` сверены admin-API; S3 — под 1/1, PVC 20Gi Bound, LAN `/` → 302 `/login`, `/login` → 200. Образ, коннектор `openai_whisper` и SSO-переменные — как в §4 без правок. S4–S6 не сняты |
| v1.0 | 2026-10-28 | Первая версия. Живой замер: digest и размеры `-lite`/`-alpha`, отсутствие Helm-чарта (репозиторий + Artifact Hub), коннекторная архитектура ASR (ловушка `asr_endpoint` vs `openai_whisper`), SSO-переменные и callback из кода, `ALLOW_REGISTRATION=true` по умолчанию, свободная RAM 03, состояние `whisper-turbo`. Не установлено |
