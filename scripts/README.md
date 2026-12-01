# scripts

Health-скрипты стенда (кластер и обвязка) и вспомогательные операции. Health-скрипты — stdlib-only;
прогресс печатают в stderr, результат — в stdout; цвет только в TTY.

## Health-скрипты

### k8s_health.py — кластер

```bash
python3 scripts/k8s_health.py            # полный аудит (~10 с)
python3 scripts/k8s_health.py --brief    # только WARN/FAIL
python3 scripts/k8s_health.py --json     # машинный вывод
python3 scripts/k8s_health.py --no-ssh   # без живого замера нод по SSH
```

Флаги: `--kubeconfig` (по умолчанию `~/.kube/demo-ai-lab.conf`), `--context`, `--ssh user@host`
(повторяемо), `--no-ssh`, `--no-origin` (алиас `--no-external`), `--timeout S`, `--brief`, `--json`,
`--no-color`, `--restart-window-hours H` (окно «свежего» рестарта, по умолчанию 24 ч).

Рестарты: WARN ставится **только за свежий** рестарт — последний `lastState.terminated.finishedAt`
контейнера внутри окна (`--restart-window-hours`, по умолчанию 24 ч). Накопленный `restartCount`
(он живёт с подом с начала его жизни: перезагрузки нод, старые грабли) идёт отдельной
информационной строкой «Накопленные рестарты (история)» и WARN не поднимает — иначе борд краснеет
от истории, которую нельзя сбросить иначе как пересозданием пода. Состояние между запусками не
хранится: окно считается по timestamp внутри самого пода.

Проверяет: API через VIP → ноды+pressure → health-gate подов → кворум etcd → control-plane/kube-vip →
Argo/Longhorn/Higress (гейт служебных UI: `argo`/`hgc`/`lng` из LAN + файл wasm + оба `WasmPlugin` +
проверка allow-списка — `10.0.0.0/8` там означал бы, что гейт пропускает не-LAN;
публичная поверхность Keycloak: нет catch-all, админ-пути `404`; снятые технические пути `hm.` —
`/api/status`, `/api/health` → `404`) → железо по SSH →
диски (NVMe medium errors по журналу ядра) → origin в LAN (`.230` + сертификат) → периметр агентов
(объекты NetworkPolicy `her`/`dsh` + проба чужой БД из пода). Внешний путь (DNS reg.ru → haproxy
на внешней VM → hop → origin) — в `env_health.py`.

SSH-цели: `--ssh` → env `K8S_HEALTH_SSH="u@h,u@h"` → `ansible/hosts.cluster.yml` (+env `K8S0X_USER`) → `inventory.local.md`.

### netpol_check.py — периметр агентов

```bash
python3 scripts/netpol_check.py               # объекты, каталог = правило, пробы (exec — медленно)
python3 scripts/netpol_check.py --no-probes   # без exec: объекты и сверка с конфигами агентов
```

Флаги: `--kubeconfig`, `--context`, `--timeout S`, `--no-probes`, `--brief`, `--json`, `--no-color`;
коды 0/2/1. Проверяет (правило — `references/agent-network-policy.md`): набор объектов в `her`/`dsh`,
«одна цель — один объект», инвариант каталога (`mcp_servers.*.url` покрыт правилом, лишних нет) и
пробы «открыто/закрыто» из подов.

### env_health.py — обвязка

```bash
python3 scripts/env_health.py                 # DNS + внешняя VM + публичный путь + check-host
python3 scripts/env_health.py --brief         # только WARN/FAIL
python3 scripts/env_health.py --no-vm         # без SSH к внешней VM
python3 scripts/env_health.py --no-check-host # без подтверждения из внешних точек
python3 scripts/env_health.py --expect-open-world  # мир должен видеть стенд (после открытия SG)
```

Флаги: `--vm user@host`, `--no-dns`, `--no-vm`, `--no-path`, `--no-check-host`, `--expect-open-world`,
`--samples N`, `--timeout S`, `--brief`, `--json`, `--no-color`.

Проверяет (схема 2026-11-05: вход — haproxy на внешней VM, DNS на reg.ru):
- **DNS** — делегирование в реестре `.ru` (+ TTL = цена смены NS), ответы пяти публичных резолверов
  (сверка, что все отдают один адрес), TXT `v=MCPv1` (верификация MCP-реестра), отсутствие `AAAA`,
  TTL записей (сутки на правку = WARN);
- **внешняя VM** — SSH-доступ и ресурсы, `haproxy` на `:443` и владелец порта (`traefik`/`uptime-kuma`
  выведены), слушатели hop-ов `18443/18444`, бэкенды через stats-сокет (`UP/DOWN`), ответ origin через
  hop, туннельный вход `19443` как резерв; **`:80` + ACME-редирект** (`301` на https с сохранением
  пути): без него валидатор Let's Encrypt не дойдёт до токена и серты тихо перестанут продлеваться;
- **публичный путь** — запросы через `--resolve` на адрес из DNS: коды, `ssl_verify_result`
  (должен отдаваться публичный LE), ACME-редирект `:80 → 301`, сервис `hm.demo-ai-lab.ru`
  (`/login` + своя цепочка серта; `/api/status` и `/api/health` снаружи обязаны быть `404` —
  сняты `request-block`), негативные проверки (чужой SNI, заход по IP), SNI-денилст служебных UI
  и админ-пути `auth.` (снаружи допустимы `404`/`403`/TLS-обрыв; `200`/`302` = FAIL — периметр не
  завершён);
- **снаружи** — check-host.net; провал внешних точек трактуется как WARN, пока SG держит `443`
  закрытым, и как FAIL с `--expect-open-world`.

Креды и цели: `--vm` → env `ENV_HEALTH_VM` → `inventory.local.md`. API DNS-провайдера не нужен —
зона обслуживается reg.ru вручную. Адрес входа не хардкодится: берётся из публичного DNS. Секретов
в скрипте нет.

## Контракт и общие правила

Коды выхода: `0` — всё зелёное, `2` — WARN, `1` — FAIL. Цвет: зелёный/жёлтый/красный/серый по
критичности, включается в TTY; гасится `--no-color`, `NO_COLOR=1`, `--json`; `FORCE_COLOR=1` включает в пайпе.
Ход работы виден строками `… шаг` в stderr; в `--json` прогресс выключен, stdout остаётся чистым JSON.

Разбор не-зелёного — `references/health-runbook.md` (кластер) и
`architecture/specs/external-access-spec.md` §E7 (обвязка внешнего доступа).

## Как писать и расширять чеки

**Язык — Python 3 (только stdlib), не bash и не PowerShell 7.** Аргумент фактический, не вкусовой:
`python3` + `PyYAML` есть на всех нодах, а **`jq` нет ни на одной** — bash-вариант
`kubectl -o json | jq` тянет новую зависимость на каждый хост, а без jq остаётся разбор текстового
вывода (`get`/`describe` без `-o json`), т.е. ровно «сбор информации по крупицам». PowerShell 7 стоит
на всех нодах (snap 7.6.6), но консоль Mac — 7.5.4: нужен `#Requires -Version 7.2` и политика
синхронного патча; берём только если в контуре появится Windows-сегмент.

**Правило класса: один верхнеуровневый идемпотентный запрос на домен, ноль обходов объектов.**
Замена `kubectl describe` и grep'а логов:

- API-сервер: `kubectl get --raw='/readyz?verbose'` — все проверки одним ответом.
- Ноды: `kubectl get nodes -o json` → `status.conditions[type=Ready|…Pressure]`.
- Нагрузки: ОДИН bulk `kubectl get pods,deploy,sts,ds,svc,ingress -A -o json` → сверка с декларативным
  списком `(kind, ns, name, minReady)` по `readyReplicas`/`updatedReplicas`/`observedGeneration`;
  события и `describe` не читать.
- Argo CD: `kubectl get applications.argoproj.io -A -o json` → `status.health.status` +
  `status.sync.status` — собственный агрегат здоровья не писать, он уже посчитан.
- Ожидание/раскатка: `kubectl wait --for=condition=Ready … --timeout=…`, `kubectl rollout status`.
- Внешние точки: по одному HTTP-запросу, параллельно (`concurrent.futures`), общий бюджет таймаута на
  прогон; печатать код+латентность, тело ошибки — только при не-200.
- Runtime-условия (Certificate Ready, Longhorn node Ready, тоннель) — из `conditions` CR, а не из логов.

**Контракт скрипта (такой у `scripts/k8s_health.py` — следовать ему, а не изобретать второй):**
флаги `--brief` / `--json` / `--timeout`, коды выхода `0` = всё зелёное, `2` = есть WARN, `1` = есть FAIL
(машиночитаемый режим возвращает `{worst, counts, checks[]}` с `status` по каждому чеку), проверка =
чистая функция «снапшот → вердикт» (повторный запуск ничего не меняет).
Поток вывода: шаг объявляется в stderr (`… <шаг>`), вердикт шага печатается сразу по готовности с его
временем — длинные шаги (внешний путь, VIP по SSH) не должны выглядеть зависанием; `--json` прогресс
выключает, цвет — только оформление (TTY / `--no-color` / `NO_COLOR` / `FORCE_COLOR`).
Гонять с консоли (`KUBECONFIG=~/.kube/demo-ai-lab.conf`), не на нодах — там user-kubeconfig нет.

**Грабли написания самих чеков:**
- **Образ etcd — distroless: shell нет.** `kubectl exec <etcd-pod> -- sh -c 'etcdctl …'` падает;
  `etcdctl` вызывать напрямую аргументами: `kubectl exec -n kube-system etcd-k8s-01 -- etcdctl
  --endpoints=https://127.0.0.1:2379 --cacert=… --cert=… --key=… member list`.
- Вывод `member list` разделён запятыми С ПРОБЕЛОМ (`id, started, k8s-03, …`): поля стрипить перед
  сравнением, иначе `f[1] == "started"` не совпадёт и чек соврёт «кворума нет» при живом etcd.
- `kubectl logs` у CrashLoop-пода отдаёт последнюю попытку и может выглядеть «старьём»: для вердикта
  брать статусы/`conditions`/счётчики рестартов, логи — только как контекст к причине.
- `kubectl exec` без stdin у static-подов висит дольше обычного — оборачивать в таймаут (10–30 с).
- Если SSH-цели берутся разбором `inventory.local.md` по шаблону `user@ip`, в список попадает и роутер
  (`admin@192.168.10.1`): фильтровать цели по фактическому набору InternalIP из `get nodes`, иначе
  счётчик нод и опрос уезжают на лишний хост.

## Прочие скрипты

### llm_stats.py — статистика внешнего маршрута

Разбор access-лога шлюза: consumer, модель, токены, коды ответов и цена защиты. Это **не health-проверка**,
а наблюдаемость маршрута `llm-svc.`; команды, колонки, поля `ai_log`, счётчики квот и приёмы показа —
`cases/02-proxy-dlp-guard.md`, «Как смотреть статистику проксирования и использование лимитов».

Флаги: `--tail N`, `--since 10m|1h|2d`, `--host <хост>` (повторяемо), `--namespace`, `--selector`,
`--stdin` (лог из stdin вместо `kubectl`), `--last N` (сколько запросов в таблице), `--json <файл>`,
`--events-only` (только ответы плагинов: страж/DLP/квоты).

### llm_probe.py — две пробы защит маршрута (кейс 02)

Два запроса и два вердикта: DLP (`0/9` — цифры модель считает, ПДн не видит) и страж (`403` на
джейлбрейк, обычный запрос следом — `200`). Ключ — `LLM_SVC_KEY` или `svc_api_key=` из `llm.local.md`;
значение в вывод не попадает. Флаги: `--host`, `--key-file`, `--json`, `--dlp-only`, `--timeout`.
Коды: `0` — обе защиты работают, `1` — расхождение, `2` — нет ключа, `3` — страж не поднят.
Сценарий показа — `cases/02-proxy-dlp-guard.md`, тексты проб — `examples/02-proxy-dlp-guard.md`.

### tts_demo.py — синтез речи с клоном голоса (кейс 08)

Один запрос в `/v1/audio/speech` вместе с референсом и замер: время ответа, длительность и частота
полученного wav. Ключ — `GPUSTACK_API_KEY` или `--key-file` (строка `tts-demo …` приватного файла;
значение в вывод не попадает). Сценарий показа — `cases/08-tts-voice-clone.md`, контракт —
`architecture/specs/tts-spec.md` §5.

```bash
python3 scripts/tts_demo.py --text-file /tmp/text.txt --ref-audio examples/audio/tts-voice-clone-ref-01.wav
python3 scripts/tts_demo.py --model CosyVoice3-0.5B --ref-text "<транскрипт>" --text-file /tmp/text.txt …
```

Флаги: `--model` (`Qwen3-TTS-1.7B-Base` | `CosyVoice3-0.5B`), `--text`/`--text-file`, `--ref-audio`
(обязателен), `--ref-text` (обязателен для Cosy), `--language`, `--out`, `--base`, `--key-file`.

### check_doc_links.py — ссылки в доках

Проверяет относительные ссылки в `*.md` (markdown-ссылки и **пути к `*.md`** в бэктиках); пути к
YAML/каталогам/JSON не проверяются — их сверять глазами. Битые печатает как
`файл:строка: нет файла: путь`, код выхода 1. Гонять перед коммитом (процедура — `AGENTS.md`);
не проверяются только `*.local.md` (приватные, в git не попадают).

### hygiene_scan.py — гейт гигиены публикации

```bash
./scripts/hygiene_scan.py            # staged-дифф: только добавленные строки (перед коммитом)
./scripts/hygiene_scan.py --tree     # всё дерево, tracked + untracked
./scripts/hygiene_scan.py --history  # история всех коммитов (медленно)
```

Классы и куда переносить найденное — `HYGIENE.md`; процедура — `AGENTS.md`. STOP (код 1):
секреты и присвоение значений, MAC, внешние IPv4 (LAN стенда/loopback/TEST-NET/публичные резолверы
и anycast-CDN разрешены), координаты, ПДн-маркеры, приватный файл в индексе. REVIEW (код 0 с
пометкой): ИБ-маркеры, VPN/VLESS-материал, логин «юзер@хост», чужие e-mail на публичных доменах.
Код `2` — сканер не отработал: вердикт недействителен, перезапускать.

### grafana_import.sh — дашборд «неймспейсы» во встроенной Grafana Higress

```bash
./scripts/grafana_import.sh                     # импорт/обновление scripts/grafana/namespaces-dashboard.json
./scripts/grafana_import.sh --file <json>       # другой дашборд (uid/заголовок — из файла)
./scripts/grafana_import.sh --host h --ip i     # не стендовые адреса (env HGC_HOST/HGC_IP)
```

Встроенный dashboard Higress Console — это Grafana+Prometheus+Loki из чарта `higress-console`
(`global.o11y.enabled=true`), наружу торчит только через консоль под `/grafana/**`. Скрипт логинится
в консоль (`/session/login`), резолвит uid datasource Prometheus и делает `POST /api/dashboards/db`
с `overwrite: true` — повторный прогон обновляет дашборд, а не плодит копии. В JSON вместо uid
datasource стоит плейсхолдер `__PROM_UID__`, его подставляет скрипт (uid уникален для инсталляции).

Права: прокси консоли требует её сессионную куку, а писать в Grafana может только админ — поэтому
запросы идут с `-b <cookie> -u admin:<pw>`. Оба пароля берутся из `higress-console-admin.local.md`
(env `HGC_PASSWORD` / `GRAFANA_ADMIN_PASSWORD`), в вывод не печатаются. Пароль Grafana тот же, под
которым в Grafana ходит сама консоль (`podEnvs.HIGRESS_CONSOLE_DASHBOARD_USERNAME/PASSWORD`, дефолт
`admin`/`admin`) — менять его без правки `podEnvs` нельзя, иначе `/dashboard/info` отдаёт 500.

Дашборд показывает то, чего нет в штатном: неймспейс берётся из имени envoy-кластера
(`outbound|<port>||<svc>.<ns>.svc.cluster.local`) и из cadvisor — req/s, доля 5xx, p90, ТОП сервисов,
CPU/память/сеть/поды по всем неймспейсам. Штатный «Higress Dashboard» привязан к неймспейсу самого
шлюза (`label_values(envoy_server_live, higress)` → только `higress-system`).

### higress_console_upgrade.sh — апгрейд консоли и размеры томов o11y

```bash
./scripts/higress_console_upgrade.sh --check   # preflight: helm upgrade --dry-run=server, без изменений
./scripts/higress_console_upgrade.sh           # апгрейд + догон FS-resize + подъём подов
```

Значения — `ansible/values-higress-console.yaml` (без секретов): `o11y.enabled`, `ingressClass` и размеры
PVC (Prometheus 2500Mi, Loki 2000Mi, Grafana 1Gi) плюс ресурсы Prometheus (76k серий не влезали в 2Gi —
OOMKilled, `exit 137`).

Почему только скриптом:

- «голый» `helm upgrade` берёт дефолты чарта → `o11y.enabled: false` **удаляет** Prometheus/Grafana/Loki,
  а `podEnvs.HIGRESS_CONSOLE_DASHBOARD_*` пропадают (витрина `/dashboard` → 500);
- дефолтные размеры PVC меньше живых → API запрещает уменьшать том, релиз уходит в `failed`
  (плюс известный SSA-конфликт `.data.grafana.ini`, который ловит preflight);
- Deployment'ы чарта объявлены без `strategy`, а тома RWO: при смене шаблона новый под не может взять
  flock на `/prometheus/lock` → скрипт гасит поды ДО апгрейда и поднимает после (эмуляция Recreate);
- расширение PVC в Longhorn завершается только при повторном монтировании — скрипт ждёт `capacity`
  и при необходимости перезапускает под.

Loki-retention чартом не настраивается (конфиг целиком в шаблоне) — рост ограничен только размером тома;
у Prometheus retention 6h захардкожен в шаблоне и служит естественным ограничителем объёма.

### infra_wasm_plugins.sh — wasm для гейта служебных UI

Собирает официальные плагины Higress `ip-restriction` и `basic-auth` из тега `v2.1.9` и заливает их
в том `wasm-store` (ns `higress-system`), откуда их берут `WasmPlugin` `lan-only-ui`
(`gitops/infra-apps/infra/lan-only-ui.yaml`) и `longhorn-ui-basic-auth` (`scripts/longhorn_ui_auth.sh`).
OCI-путь реестра Higress анонимно не тянется (`401` на `higress/plugins/*`), поэтому сборка локальная —
тем же способом, что в официальном `plugins/wasm-go/Dockerfile`
(`GOOS=wasip1 GOARCH=wasm go build -buildmode=c-shared`).

```bash
scripts/infra_wasm_plugins.sh            # собрать и залить, в конце самопроверка
scripts/infra_wasm_plugins.sh --check    # файл в томе + отдача по spec.url из gateway-пода
scripts/infra_wasm_plugins.sh --dry-run  # только сборка, в кластер ничего
```

Требования: `go` 1.24+, `git`, `kubectl` (context по умолчанию `demo-ai-lab`, env
`DEMO_KUBE_CONTEXT`). После заливки — `kubectl -n higress-system apply -f
gitops/infra-apps/infra/lan-only-ui.yaml`; рестарт gateway не нужен (Envoy повторяет загрузку wasm).
Если плагин уже был загружен с ошибкой конфига, симптом другой — `500` на хостах правила, разбор в
`architecture/specs/external-access-spec.md` E9.2.

### longhorn_ui_auth.sh — логин Longhorn UI (`lng.`)

Basic Auth на Higress поверх сетевого allowlist (`architecture/specs/external-access-spec.md` E9.3:
у UI нет своей авторизации, а `/v1/*` — полный контроль дискового слоя). Плагин `basic-auth` берётся
из тома `wasm-store`; объект `longhorn-ui-basic-auth` живёт **вне Argo**, потому что `credential`
инлайнится в `WasmPlugin` (`secretRef` в Higress нет) — в git только шаблон
`gitops/infra-apps/infra/templates/longhorn-ui-basic-auth.yaml.tpl`.

```bash
scripts/longhorn_ui_auth.sh              # создать креды (если нет), отрендерить, применить
scripts/longhorn_ui_auth.sh --dry-run    # только рендер (пароль замаскирован)
scripts/longhorn_ui_auth.sh --rotate     # новый пароль; старый перестаёт работать сразу
scripts/longhorn_ui_auth.sh --check      # из LAN: без кредов 401, с кредами 200, /v1/volumes 200
```

Креды — `lng-admin.local.md` (gitignored, `*.local.md`), пароль 32 hex, печать значений в вывод не
предусмотрена. После `--rotate` браузер попросит пароль заново; `k8s_health.py` ждёт у `lng` `401`
без кредов, поэтому «200 без логина» он покажет как FAIL.

### keycloak_demo_pool.py — пул демо-учёток realm `dev`

Admin API снаружи закрыт (админ-пути не маршрутизируются), поэтому сначала port-forward:
```bash
kubectl --context demo-ai-lab -n keycloak port-forward svc/keycloak 18080:8080 &
python3 scripts/keycloak_demo_pool.py --base http://127.0.0.1:18080 \
    --delete-prefix devrel --prefix hlpp --count 40        # + --dry-run для примерки
```
Удаляет `--delete-prefix`-пул, создаёт `--prefix-NN` (`temporary=false`, роль `--role`,
`firstName`/`lastName` — без них password-grant отвечает «Account is not fully set up»),
перезаписывает секцию «Пул демо-учёток» в `keycloak-users.local.md` (0600, вне git);
пароли только в файл, в stdout — сводка, повторный прогон = ротация паролей.

### rag_models_up.py — подъём bge-моделей по очереди

Обе модели запинены на один iGPU (`k8s-01:rocm:0`), поэтому стартуют строго по одной — иначе
`ready_replicas` не доходит до 1 ни у одной и `/v1/embeddings` отдаёт `404` (индексация встаёт):
```bash
python3 scripts/rag_models_up.py           # состояние, код 0 если обе ready
python3 scripts/rag_models_up.py --up      # bge-m3 → bge-reranker-v2-m3, потом проба API
```
Ключ GPUStack — из `ragflow.local.md` (gitignored). Причина и разбор — `rag-spec` §14.

### Секреты и служебные

Все `*_secrets.sh` — тонкие обёртки над `scripts/lib/secrets_common.sh` (контекст кластера, чтение
`*.local.md`, идемпотентный `create --dry-run=client | apply`, генерация значений в `--init`, права 0600);
библиотека не запускается сама и значений не печатает. Правя один скрипт, общий каркас держим здесь.

`keycloak_secrets.sh`, `keycloak_seed.py`, `mcp_registry_secrets.sh`, `yandex_search_secrets.sh`, `docling_secrets.sh` — разовые
операции с кредами и сидом (значения только из локального приватного хранилища, в git — имена ресурсов);
`gpustack_secrets.sh` — три Secret'а GPUStack, которые нельзя рендерить чартом под Argo
(`registration-token`, `gpustack-jwt-key`, `gpustack-oidc`; без флага — проверка, `--init` — создать
недостающие; ADR-0011);
`llm_proxy_plugins.sh` — рендер Wasm-плагинов шлюза; `render_diagrams.py` — рендер диаграмм
(`*.excalidraw`, `*.html`, `*.md` с блоком ```mermaid → одноимённый `.jpg`).
