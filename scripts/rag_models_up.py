#!/usr/bin/env python3
"""R5 — поднять bge-модели стенда в GPUStack по очереди (спека rag-spec §14).

Почему по очереди: обе модели запинены на один iGPU (`k8s-01:rocm:0`, общий GTT из системной
памяти). Пока одна грузит веса и компилирует ядра, у второй не хватает ресурса — она не успевает
открыть порт за окно ожидания GPUStack, и сервер пересоздаёт инстанс. Две одновременные загрузки
душат друг друга: `ready_replicas` не доходит до 1 ни у одной, а `/v1/embeddings` отдаёт 404 —
индексация в RAGFlow встаёт на прогресс 0.8 с нулём чанков.

    python3 scripts/rag_models_up.py           # только состояние, код 0 если обе ready
    python3 scripts/rag_models_up.py --up      # поднять по очереди: bge-m3 → reranker
    python3 scripts/rag_models_up.py --up --timeout 900

Ключ GPUStack читается из `ragflow.local.md` (gitignored) по префиксу строки, значение
не печатается. Код возврата: 0 — обе модели ready, 1 — не поднялись за отведённое время.
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "ragflow.local.md"
API = "https://api.demo-ai-lab.ru/v2"
EMBEDDINGS = "https://api.demo-ai-lab.ru/v1/embeddings"
RERANK = "https://api.demo-ai-lab.ru/v1/rerank"
# Порядок старта: сначала эмбеддинги (без них не индексируется ничего), потом rerank.
MODELS = [("bge-m3", "embedding"), ("bge-reranker-v2-m3", "reranker")]


def key() -> str:
    """Последний токен в обратных кавычках в строке `- GPUStack API key`."""
    for line in SRC.read_text(encoding="utf-8").splitlines():
        if line.startswith("- GPUStack API key"):
            toks = re.findall(r"`([^`]+)`", line)
            if toks:
                return toks[-1].strip()
    sys.exit(f"{SRC.name}: строка `- GPUStack API key` не найдена")


def api(path: str, method: str = "GET", body=None, timeout: int = 60):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        f"{API}/{path}", data=data, method=method,
        headers={"Authorization": f"Bearer {key()}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}", "body": e.read()[:200].decode(errors="replace")}


def find(name: str):
    for m in api("models?page=1&page_size=100").get("items") or []:
        if m.get("name") == name:
            return m
    sys.exit(f"модель {name} в GPUStack не найдена")


def state(name: str) -> tuple[int, list[str]]:
    m = find(name)
    insts = (api(f"models/{m['id']}/instances").get("items") or [])
    return m.get("ready_replicas") or 0, [
        f"{i.get('name')}:{i.get('state')}:r{i.get('restart_count')}:port{i.get('port')}" for i in insts
    ]


def set_replicas(name: str, replicas: int) -> None:
    m = find(name)
    skip = {"id", "created_at", "updated_at", "ready_replicas", "state", "instances", "status"}
    body = {k: v for k, v in m.items() if k not in skip}
    body["replicas"] = replicas
    r = api(f"models/{m['id']}", "PUT", body, timeout=90)
    if "error" in r:
        sys.exit(f"{name}: не удалось выставить replicas={replicas}: {r['error']} {r.get('body', '')}")


def wait_ready(name: str, timeout: int) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        ready, insts = state(name)
        print(f"  [{int(time.time() - t0):>4}s] {name}: ready={ready} {' '.join(insts)}", flush=True)
        if ready >= 1:
            return True
        time.sleep(10)
    return False


def probe(name: str, kind: str) -> str:
    if kind == "embedding":
        url, body = EMBEDDINGS, {"model": name, "input": ["проверка связи"]}
    else:
        url, body = RERANK, {"model": name, "query": "проверка связи", "documents": ["тест"]}
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {key()}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return f"{r.status}"
    except urllib.error.HTTPError as e:
        return f"{e.code}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Состояние и последовательный подъём bge-моделей стенда")
    ap.add_argument("--up", action="store_true", help="поднять по очереди (bge-m3 → reranker)")
    ap.add_argument("--timeout", type=int, default=600, help="секунд на модель (по умолчанию 600)")
    a = ap.parse_args()

    if not a.up:
        bad = 0
        for name, kind in MODELS:
            ready, insts = state(name)
            print(f"{name:<22} ready={ready} {' '.join(insts)}")
            if ready < 1:
                bad += 1
        return 0 if bad == 0 else 1

    for name, kind in MODELS:
        print(f"{name}: поднимаю…", flush=True)
        if state(name)[0] < 1:
            set_replicas(name, 1)
        if not wait_ready(name, a.timeout):
            print(f"{name}: НЕ поднялась за {a.timeout}s", file=sys.stderr)
            return 1
        print(f"{name}: ready, проверка API → {probe(name, kind)}", flush=True)
    print("обе модели готовы")
    return 0


if __name__ == "__main__":
    sys.exit(main())
