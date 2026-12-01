#!/usr/bin/env bash
# R1 — Secret'ы ns rag из `ragflow.local.md` (gitignored, спека rag-spec §3).
# Значения не печатаются ни в stdout, ни в stderr — только имена ключей.
#
#   ./scripts/rag_secrets.sh --init   # один раз: заполнить заглушки `change_me` в ragflow.local.md
#   ./scripts/rag_secrets.sh          # создать/обновить 5 Secret'ов
#
# Источник — markdown-список; строки адресуются по ПРЕФИКСУ, значения берутся из обратных кавычек
# (`toks`), само значение — последний токен строки. Перестановка разделов файл не ломает.
# `--init` заполняет только незаполненные поля (литерал `change_me`) и не трогает уже стоящие
# значения — повторный запуск безопасен. Запускать ДО первого синка Argo: без Secret'ов поды
# висят в CreateContainerConfigError.
set -euo pipefail
# shellcheck disable=SC1091  # путь к библиотеке динамический: $0
. "$(dirname "$0")/lib/secrets_common.sh"
cd "$(dirname "$0")/.."

NS=rag
SRC=ragflow.local.md

toks() { # toks <префикс строки> — токены в обратных кавычках, по одному в строке
  awk -v p="$1" 'index($0,p)==1' "$SRC" | head -1 | grep -o '`[^`]*`' | tr -d '`'
}
last() { toks "$1" | tail -1; }          # значение строки
nth() { toks "$1" | sed -n "${2}p"; }    # nth <префикс> <N> — N-й токен

sc_need_file "$SRC" "он создан вместе со спекой (§3)"

if [ "${1:-}" = "--init" ]; then
  umask 077
  # Пароли — [A-Za-z0-9] (совместимы с DSN, MySQL/ES/MinIO), длина 24. `ragflow` — имя, не секрет.
  # Ключ llm-svc не генерируется: он общий со spk/owu и лежит в `llm.local.md` (`svc_api_key`).
  llm_src=$(sc_val_eq svc_api_key llm.local.md || true)
  [ -n "$llm_src" ] || { echo "llm.local.md: нет svc_api_key — ключ llm-svc не заполнится" >&2; }
  python3 - "$SRC" \
    "$(sc_rand_safe 24 24)" "$(sc_rand_safe 24 24)" "$(sc_rand_safe 24 24)" \
    "$(sc_rand_safe 24 24)" ragflow "$(sc_rand_safe 24 24)" \
    "$(sc_rand_safe 24 24)" "$(sc_rand_safe 24 24)" "$(sc_rand_safe 24 24)" "$llm_src" <<'PY'
import re, sys

(path, admin, data, data2, mysql_root, mysql_user, mysql_pw, minio_pw, kvrocks_pw,
 es_pw, llm_pw) = sys.argv[1:]

# (префикс строки, [(номер токена: 0 = последний, значение)]) — только незаполненные (`change_me`).
plan = [
    ("- admin", [(0, admin)]),
    ("- пользователь `data`", [(0, data)]),
    ("- (резерв) пользователь `data2`", [(0, data2)]),
    ("- MySQL:", [(2, mysql_root), (3, mysql_user), (4, mysql_pw)]),
    ("- MinIO:", [(0, minio_pw)]),
    ("- Infinity", [(0, es_pw)]),
    ("- Kvrocks:", [(0, kvrocks_pw)]),
    ("- `llm-svc` статический", [(0, llm_pw)]),
]

lines = open(path, encoding="utf-8").read().splitlines(True)
filled = 0
for prefix, edits in plan:
    for i, line in enumerate(lines):
        if not line.startswith(prefix):
            continue
        for num, value in edits:
            spans = list(re.finditer(r"`([^`]*)`", line))
            if not spans:
                break
            span = spans[-1] if num == 0 else spans[num - 1]
            if span.group(1).strip() != "change_me":
                continue
            line = line[: span.start(1)] + value + line[span.end(1):]
            filled += 1
        lines[i] = line
        break
open(path, "w", encoding="utf-8").writelines(lines)
print(f"ragflow.local.md: заполнено полей — {filled} (значения не печатались)")
PY
  sc_seal "$SRC"
  exit 0
fi

sc_kubeconfig

# Учётные записи RAGFlow: admin — bootstrap-пароль (`--init-superuser`), data — пул демо-учёток.
admin_pw=$(last '- admin')
data_pw=$(last '- пользователь `data`')
# MySQL: `root` — <пароль>, <пользователь> — <пароль> (четыре токена строки).
mysql_root=$(nth '- MySQL:' 2)
mysql_user=$(nth '- MySQL:' 3)
mysql_pw=$(nth '- MySQL:' 4)
# MinIO: user <имя> — <пароль>.
minio_user=$(nth '- MinIO:' 2)
minio_pw=$(last '- MinIO:')
kvrocks_pw=$(last '- Kvrocks:')
gpustack_key=$(last '- GPUStack API key')
llm_key=$(last '- `llm-svc` статический')

sc_need "admin (ragflow.local.md)" "$admin_pw" 'не заполнено: %s (./scripts/rag_secrets.sh --init)'
sc_need "data (ragflow.local.md)" "$data_pw" 'не заполнено: %s (./scripts/rag_secrets.sh --init)'
sc_need "MySQL root" "$mysql_root" 'не заполнено: %s (./scripts/rag_secrets.sh --init)'
sc_need "MySQL user" "$mysql_user"
sc_need "MySQL password" "$mysql_pw" 'не заполнено: %s (./scripts/rag_secrets.sh --init)'
sc_need "MinIO user" "$minio_user"
sc_need "MinIO password" "$minio_pw" 'не заполнено: %s (./scripts/rag_secrets.sh --init)'
sc_need "Kvrocks password" "$kvrocks_pw" 'не заполнено: %s (./scripts/rag_secrets.sh --init)'
sc_need "llm-svc key" "$llm_key" 'не заполнено: %s (./scripts/rag_secrets.sh --init)'
# Ключ GPUStack `rag` заводится в UI/API GPUStack (R6): до этого Secret живёт без него — ни один
# под его не читает, провайдеры моделей настраиваются в UI RAGFlow.
case "$gpustack_key" in
  ""|change_me) echo "GPUSTACK_API_KEY пропущен: ключ rag ещё не заведён (R6)" >&2; gpustack_key= ;;
esac

sc_ensure_ns "$NS"

sc_apply "$NS" rag-db \
  "MYSQL_ROOT_PASSWORD=$mysql_root" \
  "MYSQL_USER=$mysql_user" \
  "MYSQL_PASSWORD=$mysql_pw"
sc_apply "$NS" rag-objects \
  "MINIO_USER=$minio_user" \
  "MINIO_PASSWORD=$minio_pw"
sc_apply "$NS" rag-cache \
  "REDIS_PASSWORD=$kvrocks_pw"
if [ -n "$gpustack_key" ]; then
  sc_apply "$NS" rag-models \
    "GPUSTACK_API_KEY=$gpustack_key" \
    "LLM_SVC_API_KEY=$llm_key"
else
  sc_apply "$NS" rag-models "LLM_SVC_API_KEY=$llm_key"
fi
sc_apply "$NS" rag-app \
  "ADMIN_DEFAULT_PASSWORD=$admin_pw"

echo "Secret'ы ns $NS обновлены (значения не печатались). Ключи:"
for s in rag-db rag-objects rag-cache rag-models rag-app; do
  printf '  %s: ' "$s"
  # shellcheck disable=SC2016  # go-template раскрывает kubectl, не bash
  sc_k -n "$NS" get secret "$s" -o go-template='{{range $k,$v := .data}}{{$k}} {{end}}'
  echo
done
