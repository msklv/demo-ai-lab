# ADR-0001: Higress — единственный ingress-контроллер стенда

- Дата: 2026-10-12 · Статус: Accepted

## Ревизии

| Дата | Что изменилось |
|---|---|
| 2026-10-18 | ingress закреплён **парой k8s-02+k8s-03** на отдельный VIP `.230` (решение владельца); контекст ниже — история на дату ADR |
| 2026-10-18 (2) | уточнено по докам и чарту GPUStack 2.2.3: GPUStack **не** запрещает другие ingress-контроллеры, Higress обязателен только для его собственных маршрутов. «Один контроллер на стенд» — решение стенда, а не требование чарта |
| 2026-10-19 (3) | **установка — Higress standalone** (`higress-core` **2.1.9** — тот же пин, что сабчарт GPUStack 2.2.3), F7/F8; GPUStack ставится позже с `higress-core.enabled=false` + `gateway.ingressClassname=higress` (документированный путь доков GPUStack). Bump GPUStack ⇒ сверка пина Higress |
| 2026-10-29 (4) | добавлено сравнение Envoy / Higress / Bifrost, оценка agentgateway и отказ от LiteLLM как второго LLM-гейтвея. Решение не пересматривается: Envoy остаётся data plane под Higress |

## Контекст

Демо делится на 3 части: (1) установка инфраструктуры «во главе с GPUStack»
(бекенды, рантаймы), (2) простые сервисы (Open WebUI, RAGFlow, Docling, Speakr),
(3) агентские сервисы. Кластер — kubeadm на k8s-02/03/04.

GPUStack ≥ 2.2 в k8s-режиме ставится официальным helm-чартом
(`oci://registry-1.docker.io/gpustack/gpustack-chart`) и включает собственный
in-cluster API-шлюз **Higress** (Envoy). Чарт позволяет отключить встроенный
Higress (`higress-core.enabled=false`), но тогда в кластере обязан быть **свой**
Higress — параметр `gateway.ingressClassname` принимает только Higress; Traefik/
NGINX в этой схеме не участвуют. Требования чарта: Kubernetes ≥ 1.30, default
StorageClass (Longhorn), Node Feature Discovery для GPU-нод.

## Решение

На стенде ставится **один** ingress-контроллер — **Higress**, **standalone** (ревизия 3):
чарт `higress.io/higress-core` **2.1.9** на паре k8s-02/03, вне установки GPUStack.
Версия зафиксирована: **GPUStack v2.2.3**, чарт
`oci://registry-1.docker.io/gpustack/gpustack-chart:2.2.3` (последний стабильный релиз
на 2026-10-18; 2.3.0 — только rc-пре-релизы). Версия higress-core пинится по версии
чарта GPUStack. Traefik/NGINX не устанавливаются и не планируются. Это **решение стенда,
а не ограничение GPUStack**: соседство других контроллеров допустимо, но **свои маршруты**
GPUStack обязан обслуживать Higress — сервер создаёт Ingress'ы с аннотациями `higress.io/*`
и CRD `networking.higress.io`/`extensions.higress.io`, которые понимает только Higress.
Один контроллер на весь стенд — наш выбор: один NAT на :80/:443, единая точка роутинга и
рубильник guard-маршрута. Все сервисы частей 2/3 публикуются роутами Higress: `api.`,
`openwebui.`, `ragflow.`, `docling.`, `speakr.`, `argo.` на `*.demo-ai-lab.ru`. Higress
слушает :80/:443 на ingress-VIP `192.168.10.230` (kube-vip LB-инстанс пары 02/03) — один
адрес и для LAN (split-DNS), и для внешнего пути (внешняя VM).

## Последствия

Плюсы:
- Ингресс не зависит от GPUStack: поднимается вместе с кластером (F7/F8) и переживает
  переустановку/апгрейд GPUStack; один контроллер на весь стенд.
- Маршрутизация одна и та же из LAN и снаружи: split-DNS и внешний вход смотрят
  на ingress-VIP `.230`; проброс портов на узел не нужен.

Минусы и риски:
- helm-режим GPUStack и связка с Higress в официальной документации помечены
  **experimental** → обязательная сквозная репетиция установки до демо.
- Higress-конфиг (Ingress + Higress CRD) — новая для нас поверхность.

Реализация gateway: `Service type=LoadBalancer` + kube-vip LB-инстанс (pool `.230`, статподы 02/03),
`externalTrafficPolicy: Local` (`k8s-install-spec` F7/F8).

Референс: [GPUStack Installation via Helm](https://docs.gpustack.ai/2.2/installation/helm/).

## Альтернативы

- **Traefik + GPUStack standalone (вне k8s)** — GPUStack скриптом на k8s-04, наружу через
  Traefik-роут. Отклонено: ломает рассказ «вся инфраструктура в k8s», два способа установки
  GPUStack, лишняя точка отказа.
- **Traefik + GPUStack-helm + отдельный Higress** — два контроллера претендуют на :80/:443
  одной ноды. Отклонено: конфликт и сложность без выигрыша.
- **Bifrost, agentgateway, LiteLLM** — разобраны ниже (ревизия 4), все отклонены.

## Сравнение шлюзов: Envoy / Higress / Bifrost (ревизия 4)

Проверено по живым источникам 2026-10-29: репозитории `envoyproxy/envoy`, `higress-group/higress`,
`maximhq/bifrost`, `agentgateway/agentgateway`, маркетплейс плагинов Higress (41 плагин),
список реализаций Gateway API, доки getbifrost/agentgateway. Цифры производительности Bifrost —
заявка вендора, нами не измерялись.

| Критерий | Envoy Proxy | Higress 2.1.9 | Bifrost (maximhq) |
|---|---|---|---|
| Класс | L7-прокси / data plane, конфиг через xDS | ingress-контроллер + API/AI-гейтвей | LLM/MCP/agent-гейтвей (роутер провайдеров) |
| K8s Ingress / Gateway API | сам нет: нужен control plane (Envoy Gateway, Istio, Higress) | да: `ingressClass=higress`, реализация Gateway API, CRD `networking.higress.io`/`extensions.higress.io` | нет: ставится подом/бинарём за существующим ingress |
| Не-AI трафик (хосты, TLS, веб) | да, но конфиг руками/xDS | да — основная роль на стенде | нет: только LLM/MCP API |
| Прокси к провайдерам LLM | нет; нужен Agent Router или свой `ext_proc` | `ai-proxy`: OpenAI-контракт, несколько провайдеров | ядро продукта: 23+ провайдера, drop-in OpenAI/Anthropic |
| Guardrail / маскирование ПДн | нет (свой `ext_proc`/Wasm) | `ai-data-masking` (Wasm, ADR-0006); `ai-security-guard` — облачный, вне белого списка | enterprise-тир |
| MCP | нет; отдельный проект | `mcp-server` (REST→MCP), `mcp-proxy` по `remotes`, `allowTools` — используется (ADR-0005) | MCP-гейтвей (stdio/ws/http/openapi) |
| Ключи, квоты, бюджеты | нет; `ext_authz`/OPA руками | `ai-token-ratelimit`, `ai-quota`, JWT/OIDC/OPA | virtual keys, бюджеты, spend; OIDC-провижининг — enterprise |
| Зрелость и лицензия | Apache-2.0, CNCF | Apache-2.0 | Apache-2.0 + платный enterprise; первый коммит 2025-03, темп 2.x |

**Вердикт:** Envoy — data plane внутри Higress (отдельно не ставится); Higress **выбран** —
закрывает ingress, AI-плагины и MCP в одной точке, конфиг в git. Bifrost **не берём**: не ingress,
AI-функции дублируются плагинами Higress, второй гейтвей — лишняя точка отказа и второй набор
ключей/политик.

**agentgateway** (`agentgateway/agentgateway`, Apache-2.0, Rust; LF/AAIF, v1.7.0, conformance
Gateway API v1.3) задуман именно как общий data plane для HTTP/gRPC + LLM/MCP/A2A, но как
**единственный ingress неприменим**:
- не обслуживает классический `networking.k8s.io/v1 Ingress` — только Gateway API
  (`GatewayClass`, `HTTPRoute`/`GRPCRoute`/`TLSRoute`); все наши маршруты пришлось бы переписать;
- маршруты GPUStack не обслужит (`higress.io/*` + CRD Higress) → Higress остаётся, и
  «единственный контроллер» превращается в два;
- наш `ai-qwen-guard` — Wasm-плагин, а Wasm agentgateway не поддерживает: переписывать в
  webhook-сервис; WAF не заявлен.

**Когда да:** если стенд переедет на Gateway API целиком и GPUStack перестанет требовать Higress —
новый ADR с тестом миграции 6 маршрутов на `HTTPRoute`. Вторым гейтвеем рядом — смысла нет.

**LiteLLM** (`BerriAI/litellm`, MIT вне `enterprise/`, v1.106.6, Python + **Postgres**) — не
«лёгкий прокси», а полноценный LLM-гейтвей. Реально сильнее Higress в одном: virtual keys,
**бюджеты в деньгах**, spend по ключу/команде и отчёты. Всё остальное уже закрыто:
прокси к провайдеру — `ai-proxy`, маскирование и страж — `ai-data-masking` + `ai-qwen-guard`,
лимиты — `ai-token-ratelimit`. Не берём потому, что (1) второй data plane в LLM-пути:
`Higress → LiteLLM → провайдер`, двойная задержка на SSE и два конфига; (2) в OSS безопасность
не лучше: Vault/AWS secret managers, SSO/SCIM и audit logs — Enterprise, ключи в `config.yaml`/env;
(3) второй stateful-компонент (Postgres, миграции Prisma, master key, бэкап); (4) 1 542 релиза —
нужен пин и сопровождение; (5) умеет писать тела промптов во внешние колбэки (S3) — для ПДн риск;
(6) канал не решает: egress — это R1/E7, а не шлюз.

**Когда пересматривать:** понадобится governance, а не проксирование (несколько провайдеров,
раздача ключей, бюджеты/отчёты spend) — новый ADR, место LiteLLM **строго за Higress**:
Higress = ingress, TLS, WAF, маскирование, guard, egress-контроль; LiteLLM = ключи, бюджеты, spend.

**Проверено на стенде 2026-10-29.** В `higress-system` стоят AI-плагины поставки GPUStack
(`gpustack-ai-proxy 2.0.0-patched`, `ai-statistics 2.0.0`, `llm-ext-auth 2.0.0`,
`model-mapper`/`model-router`/`token-usage`), а маркетплейсных `ai-data-masking` и
`ai-token-ratelimit` нет. Для внешнего маршрута нужен **свой** `WasmPlugin` (не правка
`gpustack-*`, иначе снесётся апгрейдом GPUStack); ключ — из приватного хранилища, не из git.
