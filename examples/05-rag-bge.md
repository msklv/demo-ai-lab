# 05 — RAG: эмбеддинги и реранк на 780M, генерация снаружи

Поиск — на стенде (`bge-m3` + `bge-reranker-v2-m3`, 780M k8s-01), наружу уходит только отобранный контекст.

## Пример 1 — два вызова, из которых состоит RAG (03.11)

```bash
curl -sS https://api.demo-ai-lab.ru/v1/embeddings -H "Authorization: Bearer ***" \
  -H 'Content-Type: application/json' -d '{"model":"bge-m3","input":"Регламент обработки персональных данных"}'

curl -sS https://api.demo-ai-lab.ru/v1/rerank -H "Authorization: Bearer ***" \
  -H 'Content-Type: application/json' \
  -d '{"model":"bge-reranker-v2-m3","query":"срок хранения документов",
       "documents":["Документы хранятся 5 лет","Отпуск 28 дней"],"top_n":2}'
```

Результат: `/v1/embeddings` → `200`, **dim 1024**, 0,18 с (тёплый); `/v1/rerank` → `200`, 0,08 с (тёплый).
Пара держит 2,77 из 11,63 GiB GTT на 780M.

## Пример 2 — сквозной RAG (01.12)

`rag.demo-ai-lab.ru`: PDF на 30 слайдов → `COMPLETED`, **43 чанка**; вопрос из зала → топ-k **после реранка**,
score ≈ **0,995**; ответ генерации с цитатой на фрагмент. Тот же вопрос без RAG — общий ответ без опоры
на документ (контраст на слайде).

Сейчас: `bge-m3` в `starting` (инстанс на iGPU поднимается ~6 мин), `bge-reranker-v2-m3` не поднят;
`/v1/embeddings` отвечает `404 Model not found`. Перед показом — `ready_replicas=1` у обеих моделей
(`scripts/rag_models_up.py`), иначе индексация встаёт. Механика — `architecture/specs/rag-spec.md`.
