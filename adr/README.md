# ADR — Architecture Decision Records (стенд demo-ai-lab)

Решения, которые дорого менять постфактум: компонент платформы, схема сети, модель хранилища,
распределение сервисов. Рядовой пункт чек-листа или настройка — не ADR (им место в спеке).

## Как добавлять

1. Номер: максимальный `adr-NNNN` + 1; имя — `adr-NNNN-<kebab-slug>.md`.
2. Статусы: `Proposed` → `Accepted` → (при пересмотре) `Superseded by ADR-NNNN`. Решение принято
   после явного согласия владельца стенда.
3. Факты — только проверенные (живой замер / вывод команды) с датой; «проверено» и «план/гипотеза»
   разделять.
4. Пересмотр — НОВЫЙ ADR, старый помечается `Superseded` со ссылкой. Задним числом решения не
   переписываются; **исключение** (владелец, 2026-10-17): пока стенд не поднят, допустима актуализация
   «на месте». Журнал ревизий — таблица `| дата | что изменилось |` в шапке; её строки могут сжиматься
   редакторски — дата, решение и причина сохраняются, полный текст остаётся в git-истории.
5. `Статус` в реестре = `Статус` в шапке записи; расхождение — ошибка реестра, а не записи.

## Шаблон записи

    # ADR-NNNN: <Заголовок>
    - Дата: YYYY-MM-DD · Статус: Accepted | Proposed | Superseded by ADR-NNNN

    ## Ревизии            (если были; одна строка на ревизию)

    ## Контекст
    ## Решение
    ## Последствия
    ## Альтернативы (рассмотрены и отклонены)

## Реестр

Детали, замеры, ревизии и отклонённые альтернативы — в самих записях; здесь только решение.

| ADR | Статус | Дата | Решение |
|---|---|---|---|
| [0001](adr-0001-higress-as-sole-ingress.md) | Accepted | 2026-10-19 | Higress — единственный ingress; ставится standalone, GPUStack подключается через `gateway.ingressClassname` |
| [0002](adr-0002-node-storage-model.md) | Accepted | 2026-10-12 | Отдельный LV под Longhorn; пул расширен до 4 нод (+k8s-05 ×500G) |
| [0003](adr-0003-three-control-planes.md) | Accepted | 2026-10-17 | Три control-plane (stacked etcd), API — kube-vip VIP `.240`, компьют на k8s-01 |
| [0004](adr-0004-external-access-tunnel-and-vm-egress.md) | Accepted | 2026-10-18 | Внешняя VM (`haproxy :443`, TLS passthrough) + два SSH-hop'а; DNS на reg.ru (Cloudflare выведен); служебные UI — только LAN |
| [0005](adr-0005-mcp-registry-and-higress.md) | Accepted | 2026-10-24 | Реестр `modelcontextprotocol/registry` как каталог + вызовы MCP на Higress; синхронизация с Nacos отложена |
| [0006](adr-0006-guardrail-higress-qwen3guard.md) | Accepted | 2026-10-24 | Guardrail — Higress + `ai-data-masking` + Qwen3Guard во Wasm-плагине; облачные модераторы и LLM Guard/NeMo/Presidio отклонены |
| [0007](adr-0007-model-roster-and-gpu-budget.md) | Accepted | 2026-10-24 | Бюджет VRAM k8s-04 и правила сосуществования моделей; состав набора — `cases/README.md`; Radeon 780M — только RAG |
| [0008](adr-0008-external-llm-deepseek-proxy.md) | Accepted | 2026-10-29 | Внешний LLM только через Higress: `ai-proxy` + маскирование + страж fail-closed + лимиты; в эксплуатации `llm-svc.` со статическим ключом, вход по JWT (`llm.`) приостановлен |
| [0009](adr-0009-monitoring-kuvasz.md) | Accepted | 2026-11-04 | Kuvasz — единственный black-box мониторинг, один инстанс в кластере, `mon.` только из LAN; второй инстанс на VM не реализуется |
| [0010](adr-0010-skills-collection-git-repo.md) | Accepted | 2026-11-10 | Каталог скиллов — отдельный публичный репо, апстримы по пинам; self-host SkillHub и `skh.` сняты |
| [0011](adr-0011-gpustack-under-argocd.md) | Accepted | 2026-11-14 | GPUStack под Argo: чарт через kustomize `helmCharts` + патчи; `helm upgrade` запрещён, откат — `argocd app rollback` |
| [0012](adr-0012-two-agent-runtimes-hermes-and-dsh.md) | Accepted | 2026-11-17 | Два агентских рантайма (`her`, `dsh`) за одним SSO Keycloak; у dsh нативного OIDC нет — вход гейтом на Higress |
