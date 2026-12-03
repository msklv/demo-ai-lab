# gitops/ — единственная точка деплоя (F6)

`root/root-app.yaml` — app-of-apps, применяет человек один раз:
`kubectl apply -f gitops/root/root-app.yaml`; дальше — git push.
`root/applicationsets.yaml` — каждый каталог `infra-apps/<имя>` и `apps/<имя>` становится Application
с automated prune+selfHeal, `<имя>` = namespace назначения.

| Каталог | Что | Детали |
|---|---|---|
| `infra-apps/infra/` | кластерные объекты: ClusterIssuer `letsencrypt-http01`, NodeFeatureRule `nvidia-gpu-label`, `RuntimeClass nvidia`, консоль и гейт служебных UI (`ip-restriction` для `argo.`/`hgc.`/`lng.`/`mon.`), Longhorn UI | `architecture/specs/external-access-spec.md` (E5, E9) |
| `infra-apps/argocd/` | Ingress консоли Argo | там же |
| `infra-apps/keycloak/` | Keycloak + PostgreSQL | `architecture/specs/keycloak-spec.md` |
| `infra-apps/mcp-registry/` | реестр MCP | `architecture/specs/mcp-registry-spec.md`, `infra-apps/mcp-registry/README.md` |
| `infra-apps/monitoring/` | Kuvasz + PostgreSQL | `adr/adr-0009-monitoring-kuvasz.md` |
| `infra-apps/gpustack/` | чарт `gpustack-chart` через kustomize `helmCharts` | `adr/adr-0011-gpustack-under-argocd.md`, `architecture/specs/gpustack-argocd-migration.md` |
| `apps/owu`, `spk`, `doc`, `ysrch`, `rag`, `llm`, `dsh`, `her`, `mcp-github` | демо-сервисы | `<имя>/README.md` либо `architecture/specs/<сервис>-spec.md` |
| `apps/fc/` | Firecrawl — **план**, ClusterIP-only | `architecture/specs/firecrawl-spec.md` (C1–C6) |
| `mcp-servers/<svc>/server.json` | публикация сервера в каталог MCP; источник истины — git (R-M1) | `mcp.demo-ai-lab.ru` |

Правила:

- Объекты `infra-apps/infra/` кластерные: ns `infra` создаёт ApplicationSet, он остаётся пустым.
- Longhorn UI basic-auth — `WasmPlugin` **вне Argo** (креды инлайном, `secretRef` Higress не умеет):
  шаблон `infra/templates/longhorn-ui-basic-auth.yaml.tpl` (подкаталог Argo не читает), рендер —
  `scripts/longhorn_ui_auth.sh`; прочие wasm — `scripts/infra_wasm_plugins.sh`.
- GPUStack: `helm upgrade` запрещён и уже невозможен (helm-записи удалены), откат — `argocd app rollback`;
  нужен `kustomize.buildOptions: --enable-helm` в `argocd-cm` (вне git, команда — в шапке
  `kustomization.yaml`); `registration-token`/`gpustack-jwt-key` выведены из рендера (`$patch: delete` —
  иначе `lookup`+`randAlphaNum` давали новое значение на каждом рендере). Пять вспомогательных релизов
  ns `gpustack` (kueue, NFD, device-manager, csi-s3, csi-nfs) — сознательно helm, values в `values/`.
- Helm-релизы F2–F5, F8 и metrics-server (F10) — helm, не Argo; их adoption — отдельная задача
  (`architecture/specs/k8s-install-spec.md` §7).
- `mcp-servers/` лежит вне `apps/*` и `infra-apps/*`: ApplicationSet читает все файлы каталога, JSON
  без `kind` ломает рендер.
- Секреты в git не кладём — в манифестах только ссылки на Secret in-cluster. Secret'ы создаются
  скриптом **до** первого синка (`--init` один раз заполняет `*.local.md`, gitignored):

| Secret | Скрипт |
|---|---|
| `keycloak-db`, `keycloak-bootstrap` | `scripts/keycloak_secrets.sh` |
| `mcp-registry-db`, `mcp-registry` | `scripts/mcp_registry_secrets.sh` |
| `kuvasz-db`, `kuvasz-api-key` | `scripts/kuvasz_secrets.sh` |
| `registration-token`, `gpustack-jwt-key`, `gpustack-oidc` | `scripts/gpustack_secrets.sh` |
| `fc-secrets` | `scripts/firecrawl_secrets.sh` |
| Longhorn UI | `scripts/longhorn_ui_auth.sh`, креды — `lng-admin.local.md` |

`git pull --ff-only` перед push; статус — по живым подам и `architecture/ARCHITECTURE.md` §7, не по «Synced».
