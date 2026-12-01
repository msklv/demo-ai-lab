# 07 — картинка на своей карте: два промпта, два кадра

`POST /v1/images/generations` через `api.`, `Z-Image-Turbo` (vLLM-Omni, `--omni --quantization fp8`),
**512×512, 8 шагов — сценический режим**. Прогон **04.11**: каждый кадр `200` за **3,0–3,6 с**, PNG 0,77 МБ,
пик VRAM **15,3 GiB** из 15,93. Кадр 1024² работает тоже (12,8–13,4 с), но это опция для скриншотов.

## Пример 1 — фотореализм

```bash
curl -sS https://api.demo-ai-lab.ru/v1/images/generations \
  -H "Authorization: Bearer ***" -H 'Content-Type: application/json' \
  -d '{"model":"Z-Image-Turbo",
       "prompt":"A cozy wooden cabin in a snowy pine forest at dusk, warm light in the windows, photorealistic, cinematic",
       "size":"512x512","n":1,"seed":501,"num_inference_steps":8,"response_format":"b64_json"}'
```

![Изба в заснеженном лесу](images/07-cabin-snow.png)

## Пример 2 — текст в кадре

```bash
curl -sS https://api.demo-ai-lab.ru/v1/images/generations \
  -H "Authorization: Bearer ***" -H 'Content-Type: application/json' \
  -d '{"model":"Z-Image-Turbo",
       "prompt":"A vintage coffee shop storefront with a large hand-painted sign reading \"MORNING BREW\", warm evening light, photorealistic",
       "size":"512x512","n":1,"seed":77,"num_inference_steps":8,"response_format":"b64_json"}'
```

![Витрина с вывеской MORNING BREW](images/07-morning-brew.png)

Вывеска вышла **без единой опечатки** — это сильная сторона модели и главный визуальный момент кейса.
Плата за 512² — микродетали (0,26 Мп): кадр показываем в окне Playground в натуральную величину, а не
растянутым на проектор; крупный кадр — 1024² за 13 с. Ограничения вслух: кириллица в кадре слабее латиницы,
рукописный и смешанный текст.
