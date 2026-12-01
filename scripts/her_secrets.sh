#!/usr/bin/env bash
# H2 — Secret `her-secrets` (ns her) из приватных файлов репозитория.
#
# Источники (оба gitignored):
#   llm.local.md  — `svc_api_key`: статический ключ llm-svc. (Bearer → consumer llm-svc-bearer)
#   hm.local.md   — ключ GPUStack, MCP-ключ Kuvasz (basic auth панели снят: вход только через SSO)
#
#   ./scripts/her_secrets.sh --init   # один раз: дописать в hm.local.md недостающие значения
#   ./scripts/her_secrets.sh          # создать/обновить Secret и вывести только имена ключей
#
# Запускать ДО первого sync'а: без Secret под висит в CreateContainerConfigError.
# `llm_svc_key` — ключ потребителя `llm-svc-her` (спека §3): своё ведро квоты и отдельный отзыв.
# Фолбэк на общий `svc_api_key` остаётся, но по умолчанию панель ходит своим ключом.
set -euo pipefail
# shellcheck disable=SC1091  # путь к библиотеке динамический: $0
. "$(dirname "$0")/lib/secrets_common.sh"
cd "$(dirname "$0")/.."
sc_kubeconfig

NS=her
SECRET=her-secrets
SRC=hm.local.md
LLM=llm.local.md

put_if_absent() { # put_if_absent <файл> <ключ> <значение> — уже есть — не трогаем
  [ -n "$(sc_val "$2" "$1")" ] && return 0
  printf '%s: %s\n' "$2" "$3" >> "$1"
}

if [ "${1:-}" = "--init" ]; then
  sc_need_file "$SRC" "он создаётся вместе со спекой"
  umask 077
  sc_seal "$SRC"
  echo "$SRC: значения на месте (0600). Значения не печатались." >&2
  exit 0
fi

sc_need_file "$SRC"
sc_need_file "$LLM"

# Ключ потребителя `llm-svc-her` (своё ведро квоты, отдельный отзыв — hermes-spec §3).
# Фолбэк на общий `svc_api_key` — только если в hm.local.md поля ещё нет.
llm_own_key=$(sc_val llm_svc_key "$SRC" || true)
case "$llm_own_key" in ""|TBD) llm_key=$(sc_val_eq svc_api_key "$LLM") ;;
  *) llm_key="$llm_own_key" ;; esac
gpustack_key=$(sc_val gpustack_key "$SRC")
github_pat=$(sc_val github_pat "$SRC")
kuvasz_key=$(sc_val kuvasz_mcp_key "$SRC")

sc_need "llm_svc_key(hm.local.md) / svc_api_key(llm.local.md)" "$llm_key" 'пустое значение: %s (./scripts/her_secrets.sh --init)'

sc_ensure_ns "$NS"

args=(
  "HER_LLM_SVC_KEY=$llm_key"
)
# Ключ GPUStack появится после заведения `her-27b` (H3) — до тех пор Secret живёт без него.
case "$gpustack_key" in
  ""|TBD) echo "HER_GPUSTACK_KEY пропущен: gpustack_key ещё TBD (H3)" >&2 ;;
  *)      args+=("HER_GPUSTACK_KEY=$gpustack_key") ;;
esac
# MCP-ключ Kuvasz — заготовка MCP в `config.yaml` (`mcp_servers.kuvasz`, `enabled: false` до показа).
case "$kuvasz_key" in
  ""|TBD) echo "KUVASZ_MCP_TOKEN пропущен: kuvasz_mcp_key ещё не заведён" >&2 ;;
  *)      args+=("KUVASZ_MCP_TOKEN=$kuvasz_key") ;;
esac
# GitHub PAT (fine-grained, read-only) — нужен только GitHub MCP (§7.1): уходит заголовком
# Authorization per-request, под `github-mcp` секретов не получает. Нет ключа — Secret без него.
case "$github_pat" in
  ""|TBD) echo "HER_GITHUB_PAT пропущен: github_pat ещё не заведён (§7.1)" >&2 ;;
  *)      args+=("HER_GITHUB_PAT=$github_pat") ;;
esac

sc_apply "$NS" "$SECRET" "${args[@]}"

echo "Secret $NS/$SECRET обновлён. Ключи:"
# shellcheck disable=SC2016  # go-template раскрывает kubectl, не bash
sc_k -n "$NS" get secret "$SECRET" -o go-template='{{range $k,$v := .data}}  {{$k}}{{"\n"}}{{end}}'
