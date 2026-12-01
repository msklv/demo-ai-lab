# Сетевой периметр агентов: NetworkPolicy для `her` и `dsh`

Один источник правила «куда агенту можно»: спеки ссылаются сюда (`hermes-spec` §7.2, `dsh-spec` §6.2 и W8,
блокер кейса 06). Внедрение — `gitops/apps/her/50-networkpolicy.yaml`, `gitops/apps/dsh/50-networkpolicy.yaml`
плюс ingress на MCP-серверах (§4); вне его в кластере нет ни одного объекта NetworkPolicy, и периметр
держится только на ключах и LAN-гейте. Порядок с приёмкой — план `.hermes/plans/2026-12-01_031243-networkpolicy-agents.md`.

## 1. Инвариант и границы

Агент исполняет чужой текст (письмо, PDF, страница, issue) — значит его сеть это поверхность атаки, а не
удобство. Инвариант: **внутри кластера агент видит ровно то, что описано в каталоге MCP, плюс инференс,
каталог моделей и шлюз — и ничего больше: ни чужих Postgres/Redis/MinIO, ни apiserver, ни второго агента.**
Наружу (в интернет) агент ходит как хочет: **внешний трафик дополнительно не ограничиваем** (решение
владельца 28.11) — ни allowlist по именам, ни запрета на прямые вызовы. Следствие, которое надо знать, а не
обнаруживать: `git clone` в init-контейнере `seed-skills` работает как раньше (вынос скиллов в образ —
гигиена, не условие W8), а прямой вызов внешней модели мимо `llm-svc.` технически возможен — границу DLP
держат отсутствие у агента провайдерских ключей и список инструментов, а не сеть. Формулировка
ARCHITECTURE §6.2 «наружу — только разрешённое и обезличенное» (ADR-0008) для агентских подов сетью **не
обеспечивается**; жёсткий запрет egress к провайдеру — отдельное решение (allowlist на ISP/ADR-0008).

NetworkPolicy — **последний эшелон**, не замена: SSO на входе, ключи на сервисах, DLP и страж на
llm-маршруте остаются как были. Злоупотребление разрешённым инструментом она не лечит — это
`tools.include/exclude` и лимиты шлюза. Точка описания взаимодействия — **каталог MCP**
(`gitops/mcp-servers/*/server.json`, `mcp.`): запись в каталоге = разрешение, нет записи = нет правила (§5).

## 2. Разрешённый egress — таблица (имена и порты из манифестов, не «по памяти»)

| Назначение | ns / селектор | Порт | L7 | Кому | Зачем |
|---|---|---|---|---|---|
| DNS | `kube-system` / `k8s-app=kube-dns` | 53 UDP+TCP | — | оба | имена `*.svc.cluster.local` |
| Docling MCP | `doc` / `app.kubernetes.io/name=docling` | **8000** | `/mcp` (POST, GET, DELETE) | оба | PDF/URL |
| Yandex Search MCP | `ysrch` / `app=yandex-search` | **8766** | `/mcp` | оба | поиск в контуре |
| Kuvasz MCP | `monitoring` / `app=kuvasz` | **8080** | `/mcp` | оба | мониторинг |
| GitHub MCP | `mcp-github` / `app.kubernetes.io/name=github-mcp` | **8101** | `/mcp` | оба | код, issues |
| Firecrawl MCP | `fc` / `app=firecrawl-mcp` | **8080** | `/mcp` | оба | crawl, скриншоты |
| RAGFlow MCP *(план, R1–R8)* | `rag` / `app.kubernetes.io/name=ragflow` | 9380 | `/api/v1/mcp` | оба | знания |
| Каталог моделей панели | `llm` / `app=model-catalog` | **80** (svc 8080→80) | `GET /hermes-catalog.json` | только `her` | список моделей |
| Инференс | `gpustack` / `app=gpustack-server` | **30080** | `/v1/.*` | оба | локальные модели |
| Шлюз | `higress-system` (любой под ns) | **443** | — (TLS) | оба | `api.`, `llm-svc.`, `auth.`, `mcp.` |
| Интернет | `ipBlock 0.0.0.0/0` **кроме** кластера и LAN | любой | — | оба | `web_fetch`, git, внешние API |

**Явно не разрешено** (это и есть проверки §6): Docling `:5001` (веб-API, агенту не нужен); `fc` —
`nuq-postgres:5432`, `redis:6379`, `rabbitmq:5672`, `playwright-service:3000`, `firecrawl-api:3002`;
`postgres` в `keycloak` и `monitoring`; сервисы `owu`/`spk`/`rag`; `gpustack` `:443`/`:80` (UI) и весь
`/v2/*` (админ-API моделей и ключей); apiserver; поды другого агента. Интернет в этом списке **нет** — он
разрешён целиком.

**Замер 01.12 (Hubble).** Публичные имена (`api.`, `auth.`, `llm-svc.`, `mcp.`, `hm.`) резолвятся изнутри
пода в LB-VIP `192.168.10.230`, но DNAT срабатывает **до** политики: поток виден как `her/hermes →
higress-system/higress-gateway-…:443 to-endpoint`. Правило шлюза — по namespace, `ipBlock` на VIP не нужен.
Pod-сеть — Cilium cluster-pool `10.0.0.0/8` (`podSubnet 10.42.0.0/16` в `kubeadm-config` устарел),
serviceSubnet `10.99.0.0/16`. Инференс **напрямую** (не через `api.`) — затем же, почему L7 на TLS
невозможен (§7 п.5): прямой HTTP-адрес позволяет закрыть `/v2/*` политикой, внешняя модель — только шлюз.

## 3. Модель в объектах и «одна цель — один объект»

1. **allow-L4 (NP)** — DNS, шлюз, интернет: `0.0.0.0/0` с `except` на кластер, LAN и link-local, без
   `toFQDNs` и DNS-прокси.
2. **allow-L7 (CNP)** — MCP, каталог моделей, инференс: нужен путь.
3. **ingress (CNP)** — шлюз → порт агента, плюс `fromEntities: [host, remote-node]`. Замер 01.12 на
   `demo-test`: пробы kubelet проходят и под обычной default-deny NP (`policy-verdict: L3-Only INGRESS
   ALLOWED`), так что сущность `host` — страховка на смену режима, а не обязательное условие.
4. **default-deny (NP)** — пустой `podSelector`, `Ingress`+`Egress`; рядом — `acme-solver-allow` (§3.3).

L7-ограничение действует, только если цель **не** описана в L3/L4-политике: политики складываются как ИЛИ
(`NetworkPolicy` с `port: 8000` + `CiliumNetworkPolicy` с `path: /mcp` = доступ на весь порт). Каждая цель —
ровно в одном объекте.

### 3.1 `gitops/apps/her/50-networkpolicy.yaml`

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: agent-egress-l4, namespace: her}
spec:
  podSelector: {matchLabels: {app.kubernetes.io/name: hermes}}
  policyTypes: [Egress]
  egress:
    - to:
        - namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: kube-system}}
          podSelector: {matchLabels: {k8s-app: kube-dns}}
      ports: [{protocol: UDP, port: 53}, {protocol: TCP, port: 53}]
    - to: [{namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: higress-system}}}]
      ports: [{protocol: TCP, port: 443}]
    # 10.0.0.0/8 накрывает pod-CIDR (cluster-pool), serviceSubnet 10.99.0.0/16 (в т.ч. ClusterIP
    # apiserver) и backend p2p 10.20.20.0/26.
    - to: [{ipBlock: {cidr: 0.0.0.0/0, except: [10.0.0.0/8, 192.168.10.0/24, 169.254.0.0/16]}}]
---
apiVersion: cilium.io/v2
kind: CiliumNetworkPolicy
metadata: {name: agent-egress-l7, namespace: her}
spec:
  endpointSelector: {matchLabels: {app.kubernetes.io/name: hermes}}
  egress:
    - {toEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": doc, "app.kubernetes.io/name": docling}}], toPorts: [{ports: [{port: "8000", protocol: TCP}], rules: {http: [{method: POST, path: "/mcp"}, {method: GET, path: "/mcp"}, {method: DELETE, path: "/mcp"}]}}]}
    - {toEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": ysrch, "app": yandex-search}}], toPorts: [{ports: [{port: "8766", protocol: TCP}], rules: {http: [{method: POST, path: "/mcp"}, {method: GET, path: "/mcp"}]}}]}
    - {toEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": monitoring, "app": kuvasz}}], toPorts: [{ports: [{port: "8080", protocol: TCP}], rules: {http: [{method: POST, path: "/mcp"}, {method: GET, path: "/mcp"}]}}]}
    - {toEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": mcp-github, "app.kubernetes.io/name": github-mcp}}], toPorts: [{ports: [{port: "8101", protocol: TCP}], rules: {http: [{method: POST, path: "/mcp"}]}}]}
    - {toEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": fc, "app": firecrawl-mcp}}], toPorts: [{ports: [{port: "8080", protocol: TCP}], rules: {http: [{method: POST, path: "/mcp"}, {method: GET, path: "/mcp"}]}}]}
    # Каталог моделей панели (сид: model_catalog.providers.*.url) — без правила панель теряет список.
    - {toEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": llm, "app": model-catalog}}], toPorts: [{ports: [{port: "80", protocol: TCP}], rules: {http: [{method: GET, path: "/hermes-catalog.json"}]}}]}
    - {toEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": gpustack, "app": gpustack-server}}], toPorts: [{ports: [{port: "30080", protocol: TCP}], rules: {http: [{method: GET, path: "/v1/.*"}, {method: POST, path: "/v1/.*"}]}}]}
---
apiVersion: cilium.io/v2
kind: CiliumNetworkPolicy
metadata: {name: agent-ingress, namespace: her}
spec:
  endpointSelector: {matchLabels: {app.kubernetes.io/name: hermes}}
  ingress:
    - fromEntities: ["host", "remote-node"]
    - fromEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": higress-system}}]
      toPorts: [{ports: [{port: "9119", protocol: TCP}]}]
```

### 3.2 `dsh`: отличия и вход

Файл `gitops/apps/dsh/50-networkpolicy.yaml` = §3.1 с заменой `namespace: her`→`dsh` и `endpointSelector`
→ `{app.kubernetes.io/name: dsh}`; **нет** правила `model-catalog` (у `dsh` нет каталога моделей); MCP — те
же пять; ingress не один, а три (ниже). В образе `dsh` (node:24-slim) есть `curl`, но **нет `python3`** —
приёмочные пробы у него на `curl`/`node`.

```yaml
apiVersion: cilium.io/v2
kind: CiliumNetworkPolicy
metadata: {name: dsh-ingress, namespace: dsh}
spec:
  endpointSelector: {matchLabels: {app.kubernetes.io/name: dsh}}
  ingress:
    - fromEntities: ["host", "remote-node"]          # пробы kubelet на 3080/4181
    - fromEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": dsh, "app.kubernetes.io/name": dsh-auth}}]
      toPorts: [{ports: [{port: "3080", protocol: TCP}, {port: "4181", protocol: TCP}]}]
---
apiVersion: cilium.io/v2
kind: CiliumNetworkPolicy
metadata: {name: dsh-auth-ingress, namespace: dsh}
spec:
  endpointSelector: {matchLabels: {app.kubernetes.io/name: dsh-auth}}
  ingress:
    - fromEntities: ["host", "remote-node"]          # /ping
    - fromEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": higress-system}}]
      toPorts: [{ports: [{port: "4180", protocol: TCP}]}]
---
# dsh-auth — к шлюзу (discovery/JWKS/token `auth.`) и к самому dsh.
apiVersion: cilium.io/v2
kind: CiliumNetworkPolicy
metadata: {name: dsh-auth-egress, namespace: dsh}
spec:
  endpointSelector: {matchLabels: {app.kubernetes.io/name: dsh-auth}}
  egress:
    - {toEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": kube-system, "k8s-app": kube-dns}}], toPorts: [{ports: [{port: "53", protocol: UDP}, {port: "53", protocol: TCP}]}]}
    - {toEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": higress-system}}], toPorts: [{ports: [{port: "443", protocol: TCP}]}]}
    - {toEndpoints: [{matchLabels: {"k8s:io.kubernetes.pod.namespace": dsh, "app.kubernetes.io/name": dsh}}], toPorts: [{ports: [{port: "3080", protocol: TCP}, {port: "4181", protocol: TCP}]}]}
```

### 3.3 default-deny и ACME-солвер (оба ns)

cert-manager выпускает `hm`/`dsh` по HTTP-01 через Higress, а солвер живёт **в том же ns**, что агент:
namespace-wide deny без правила для него молча обрушит продление (за 30 дней до 2027-02-04 / 2027-02-21).

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: agent-default-deny, namespace: her}
spec:
  podSelector: {}
  policyTypes: [Ingress, Egress]
---
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: acme-solver-allow, namespace: her}
spec:
  podSelector: {matchLabels: {acme.cert-manager.io/http01-solver: "true"}}
  policyTypes: [Ingress, Egress]
  ingress: [{from: [{namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: higress-system}}}],
             ports: [{protocol: TCP, port: 8089}]}]
  egress: [{to: [{namespaceSelector: {matchLabels: {kubernetes.io/metadata.name: kube-system}},
                  podSelector: {matchLabels: {k8s-app: kube-dns}}}],
            ports: [{protocol: UDP, port: 53}, {protocol: TCP, port: 53}]}]
```

## 4. Ingress на самих MCP-серверах (иначе периметр односторонний)

Пока у MCP-серверов нет ingress-политик, звать их может **любой** под кластера. Тем же заходом, что §3,
каждой цели добавляется «кто может» — CNP с одним `ingress` **и `fromEntities: [host, remote-node]`**
(у всех целей пробы висят именно на запираемом порту).

| Цель | Порт | Кто пускается | Что остаётся публичным |
|---|---|---|---|
| `docling` (`doc`) | 8000 | `her/hermes`, `dsh/dsh` | — |
| `docling` (`doc`) | 5001 | шлюз, **`owu`** (`DOCLING_SERVE_URL`, кейс 04) | `doc.` для людей |
| `yandex-search` (`ysrch`) | 8766 | те же два агента | ничего: ClusterIP-only |
| `kuvasz` (`monitoring`) | 8080 | шлюз (`mon.` UI + `/mcp`), те же агенты | `mon.` по LAN-гейту |
| `github-mcp` (`mcp-github`) | 8101 | те же | ничего: ClusterIP-only |
| `firecrawl-mcp` (`fc`) | 8080 | те же | ничего: ClusterIP-only |
| `gpustack-server` (`gpustack`) | 30080 | **отложено** | шлюз → 30080 (`api.`) |

`gpustack-server` не запираем в этом заходе: в ns живут оператор, device-manager'ы, CSI и воркеры, их потоки
не сняты — закрытие ingress сорвёт инференс. Отдельная задача после инвентаря по Hubble.

## 5. Инвариант каталога (что проверять в ревью)

1. **Запись → правило:** новый MCP-сервер = `server.json` + строка в §2 + правило в CNP агентов + ingress
   на сервере, **один коммит**. **Нет записи → нет правила:** правило для неопубликованного — ошибка ревью.
2. **Порт — только опубликованный** (Docling 5001/8000): в правило идёт тот, что в конфиге агента.
3. Сверка при внедрении — `scripts/netpol_check.py` (§8 п.4): `ns:port` из CNP против `mcp_servers.*.url`
   обоих агентов и `remotes` каталога. Пока скрипта нет — руками.

## 6. Приёмка: что обязано открыться и что обязано упасть

```bash
P='import socket,sys;s=socket.socket();s.settimeout(3);sys.exit(s.connect_ex((sys.argv[1],int(sys.argv[2]))))'
# открыто → rc=0; заблокировано → rc≠0 (обычно 110, таймаут drop'а). В образе `dsh` python3 нет — там curl/node.
kubectl -n her exec deploy/hermes -- python3 -c "$P" docling.doc.svc.cluster.local 8000                # 0
kubectl -n her exec deploy/hermes -- python3 -c "$P" kuvasz.monitoring.svc.cluster.local 8080           # 0
kubectl -n her exec deploy/hermes -- python3 -c "$P" postgres.keycloak.svc.cluster.local 5432           # ≠0
kubectl -n her exec deploy/hermes -- python3 -c "$P" docling.doc.svc.cluster.local 5001                 # ≠0
kubectl -n her exec deploy/hermes -- python3 -c "$P" nuq-postgres.fc.svc.cluster.local 5432             # ≠0
kubectl -n her exec deploy/hermes -- python3 -c "$P" 10.99.0.1 443                                       # ≠0 (apiserver)
kubectl -n her exec deploy/hermes -- curl -m5 -sS -o /dev/null -w '%{http_code}\n' https://example.com   # 200
kubectl -n her exec deploy/hermes -- curl -s -o /dev/null -w '%{http_code}\n' \
  http://model-catalog.llm.svc.cluster.local:8080/hermes-catalog.json                                   # 200
kubectl -n dsh exec deploy/dsh -c dsh -- curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  http://docling.doc.svc:8000/mcp -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize"}'                                                   # 200/итог initialize
```

L7 — отдельно: запрос на разрешённый порт, но **другой путь**, обязан упасть — `curl -m3
http://docling.doc:8000/health` и `curl -m3 http://gpustack-server-cluster-ip.gpustack:30080/v2/models`.
Вердикты — `hubble observe --namespace her --verdict DROPPED` (агент ноды пода: буфер у Hubble на ноду) и
`cilium-dbg status | grep -i policy`.

Снаружи агента обязано упасть: `kubectl -n owu exec … docling.doc:8000/mcp` — MCP-порты видны только двум
агентам (§4), при этом `docling.doc:5001/health` из `owu` — `200`. Отсутствие этого пункта — самая частая
дырка: периметр настроен, а сервер открыт всем.

## 7. Грабли

1. **DNAT и VIP.** Правило пишем на поды цели, не на ClusterIP: балансировка в eBPF (Cilium 1.20.3,
   `kubeProxyReplacement=true`, kube-proxy не ставим — `k8s-install-spec` §3, F3), DNAT до политики; для
   шлюза проверено на VIP `.230` (замер 01.12). Порт в правиле — **target-порт пода**, а не порт сервиса:
   `model-catalog` публикует `8080→80`, правило на 8080 не сработало (замер 01.12). При возврате на
   iptables/kube-proxy правила перестанут совпадать с ClusterIP — тогда `toServices` (L7 не будет) либо `toCIDR`.
2. **L7 складывается как ИЛИ** (§3): одна цель — один объект.
3. **Пробы kubelet идут от узла:** на 1.20.3 они проходят и через default-deny NP (замер 01.12, `L3-Only
   ALLOWED`), поэтому `fromEntities: [host, remote-node]` — страховка: при смене `enable-policy`/host-firewall
   поды не уйдут в `0/1` молча.
4. **ACME-солвер живёт в ns агента** (§3.3) — иначе продление сертов ломается молча.
5. **TLS на шлюзе не инспектируется:** на `443` остаётся порт. Компенсации — LAN-гейт (`403` из pod-CIDR,
   `external-access-spec` E9), ключ `llm-svc.`, `/v2` — прямым HTTP-путём. Осознанно.
6. **`init` и сайдкары делят политику пода:** отдельной политики контейнеру нет — сеть одна на под.
7. **Labels шлюза ставит чарт `higress-core`** и меняются между версиями — селектор по namespace, не по label.
8. **Порядок:** `her` и `dsh` независимы; deny не рестартит под (сессия цела), смена `baseURL` в оверлее
   `dsh` — рвёт (`Recreate`). `automountServiceAccountToken: false` в обоих Deployment (сейчас нет): без
   токена агент не говорит с apiserver, даже если политику снимут при отладке.
9. **«Наружу открыто» не держит DLP** и не отменяет его: появится провайдерский ключ в
   `her-secrets`/`dsh-models` — появится и путь мимо маскирования; это ревью секретов, а не политика.

## 8. Внедрение и проверка

1. По каждому ns: **allow → приёмка §6 → `agent-default-deny` + `acme-solver-allow` → негативы.** Манифесты
   — §3.1–3.3; `her` и `dsh` независимы, откат — реверт коммита + `argocd app sync`.
2. Цели-side ingress (§4) — тем же заходом; `gpustack-server` — после инвентаря потоков.
3. Инференс у обоих агентов переводится на `http://gpustack-server-cluster-ip.gpustack.svc:30080/v1` —
   иначе L7 `/v1/.*` мёртвое правило, а `/v2/*` достижим через `api.` с ключом.
4. Автоматика: `scripts/netpol_check.py` и секция «Периметр агентов» в `scripts/k8s_health.py` — политика,
   которую не проверяет скрипт, расходится молча.
5. `cases/README` кейс 06: блокер снимается после §6; W8 в `dsh-spec` закрывается на `dsh` (остаток —
   запись вне `/opt/data`).
