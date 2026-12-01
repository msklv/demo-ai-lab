# 08 — озвучка с клоном голоса: один текст, две модели

Все данные прогона — в git: референс и два результата лежат рядом, в [`audio/`](audio/).

| Файл | Что это | Параметры |
|---|---|---|
| [`audio/tts-voice-clone-ref-01.wav`](audio/tts-voice-clone-ref-01.wav) | референс, голос владельца | 8,08 с · 16 кГц · mono · 253 КБ |
| [`audio/tts-demo-qwen3-tts-1.7b-base.wav`](audio/tts-demo-qwen3-tts-1.7b-base.wav) | результат `Qwen3-TTS-1.7B-Base` | 39,60 с · 24 кГц · mono · 1,90 МБ |
| [`audio/tts-demo-cosyvoice3-0.5b.wav`](audio/tts-demo-cosyvoice3-0.5b.wav) | результат `CosyVoice3-0.5B` | 29,76 с · 24 кГц · mono · 1,43 МБ |

## Текст — 542 знака

> ASUS Dual GeForce RTX 5060 Ti White Edition сочетает в себе высокую эффективность охлаждения и широкую
> совместимость. Передовые решения охлаждения, характерные для флагманских видеокарт, включают два
> вентилятора Axial-tech для оптимизации воздушного потока к радиатору. Видеокарта выполнена в компактном
> 2,5-слотовом форм-факторе, обеспечивающем большую производительность в меньшем пространстве. Эти
> усовершенствования делают ASUS Dual идеальным выбором для геймеров, которым нужна мощная графическая
> производительность в компактном корпусе.

## Запрос

```bash
export GPUSTACK_API_KEY=***        # ключ tts-demo
python3 scripts/tts_demo.py --text-file /tmp/text.txt \
  --ref-audio examples/audio/tts-voice-clone-ref-01.wav --out /tmp/qwen.wav

# второй ход: CosyVoice3 требует транскрипт референса
python3 scripts/tts_demo.py --model CosyVoice3-0.5B --ref-text "…" --text-file /tmp/text.txt \
  --ref-audio examples/audio/tts-voice-clone-ref-01.wav --out /tmp/cosy.wav
```

Тело запроса `POST /v1/audio/speech`: `model`, `input` (текст выше), `language: "Russian"`,
`response_format: "wav"`, `ref_audio` — base64 wav, плюс `x_vector_only_mode: true` (Qwen) либо
`ref_text` (Cosy, обязателен). `200` → `audio/wav` 24 кГц mono; без `ref_text`/`x_vector_only_mode` — `400`.

## Результат

Файлы выше — прогон **22.11** (первый, холодный): Qwen 39,60 с звука, Cosy 29,76 с. Замер **25.11** на
прогретой модели: Qwen **7,2 с** → 38,40 с звука, Cosy **9,8 с** → 22,24 с; старт моделей 132 / 111 с,
VRAM после синтеза 11,66 / 9,91 GiB. Файл Qwen совпал с прогоном 22.11 байт-в-байт — на одном входе
синтез детерминирован; у Cosy длина звука гуляет, потому что `ref_text` условный.

Разница на слух — то, ради чего кейс: два разных клона одного голоса на одном и том же входе.
