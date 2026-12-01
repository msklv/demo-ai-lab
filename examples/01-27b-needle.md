# 01 — 27B на одной карте: ответ и needle

Снято **01.12.2026** на стенде: `Qwen3.8-27B-UD`, custom backend `beellama-custom` (llama.cpp v0.4.8,
`-c 128000`, `-ctk/-ctv kvarn4`, `--spec-type draft-mtp`, `-np 1`). Прямой `/v1/chat/completions` к `api.`

## Пример 1 — короткий ответ

```bash
curl -sS https://api.demo-ai-lab.ru/v1/chat/completions \
  -H "Authorization: Bearer ***" -H 'Content-Type: application/json' \
  -d '{"model":"Qwen3.8-27B-UD","max_tokens":512,"messages":[{"role":"user",
       "content":"Одним предложением: почему 27B в 3-битном кванте помещается на 16 ГБ видеопамяти?"}]}'
```

Результат — `200` за 6,7 с: `prompt_tokens 84`, `completion_tokens 509` (448 reasoning / 62 видимых).

> Потому что 27B параметров при 3-битном квантовании занимают примерно 27 × 3 / 8 ≈ 10 ГБ на веса,
> а 16 ГБ оставляет запас под KV-кэш, буферы и накладные расходы.

## Пример 2 — needle на 71K контекста

Один user-message: ~341 000 знаков кириллического филлера двумя половинами, между ними строка-игла,
вопрос в конце (методика — `host-beellama/runbook-host-run.md` §8):

> СЕКРЕТНЫЙ КОД СИНЕЙ КИТЫ: изумруд-7742-дельта.

Вопрос: «какой секретный код синей киты указан в середине документа? Ответь ровно этим кодом.»

Результат — `200` за 76,2 с, `prompt_tokens 71 100`, `completion_tokens 147`, ответ ровно:

> изумруд-7742-дельта

Для сравнения: приёмочный прогон — 97 424 prompt-токена (`gpustack-custom-backend-spec` §1),
bare-metal 16.10 — 66 069 (`host-beellama/deploy-report-2026-10-16.md`).
