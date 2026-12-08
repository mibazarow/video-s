# M0 — отчёт этапа «Проверка идеи»

Дата: 2026-12-08. Этап M0 (раздел 11 ТЗ): скрипт-скелет без UI — состояния + 3 инструмента + раскадровка в терминале.

## Что входит в M0

- Машина состояний монтажа (`video_s/state.py`): NEW → probe → transcribe → transcript review → storyboard → plan → PLAN_APPROVED, с журналом (`journal.jsonl`) и сверкой хешей артефактов.
- Журнал событий и компактация контекста (`video_s/context.py`, `video_s/journal.py`): чекпоинт → сверка с `state.json` → новое окно.
- Гейты 1–6 (`video_s/gates.py`): один исходник, Resolve готов, fps до таймлайна, транскрипт здравый, раскадровка показана, план утверждён.
- 3 инструмента (`video_s/tools/`): `probe` (ffprobe), `transcribe` (ffmpeg + whisper-cli), `read_transcript` (чтение по диапазону).
- LLM-планировщик (`video_s/planner.py`): раскадровка (`storyboard`) и план вырезок (`plan_cuts`) с валидацией JSON, цитат и границ первых/последних 30 с.
- Терминальный пайплайн и CLI (`video_s/pipeline.py`, `video_s/cli.py`): прогон до `PLAN_APPROVED` с одобрениями человека на гейтах.
- Промпт (`prompts/system.md`, 2216 B) и 4 монтажных скилла (13–14 строк каждый).

## Проверки (механические, из C1–C3a)

- 103 unit/integration теста, 10× стабильно (`python3.14 -m unittest discover -s tests`).
- Промпт 2216 B (≤ 4 КБ).
- 4 скилла по 13–14 строк (≤ 150).
- 3 инструмента ровно (probe, transcribe, read_transcript).
- Компактация: чекпоинт 314 B в тесте C2 @ 8k window; 300 B на E2E-состоянии; этап и хеш сохранены.
- Статический пайплайн (тест с fake-раскадровкой): 40 сегментов, 2 вырезки, 41.5 с удалено, plan sha256 `1eb739e4…`. Живой E2E (LLM + Resolve): 1 вырезка, 28.5 с, sha256 `799ac0f4…`.
- LLM smoke (C1): Inkling-2-Mini, 2.81 с, 25/119 токенов.

## Живые проверки (C3b, 2026-12-08)

### Шаг 1 — LLM-планировщик на статическом транскрипте

- Модель: `Inkling-2-Mini` (локальный 122, `http://192.168.1.122:8080/v1`).
- Фикстура: `tests/fixtures/sample_transcript.json` — 40 сегментов; последний конец 178.0 с, сумма длительностей 120.0 с (паузы между сегментами); fps=30.
- `storyboard()`: **успех**, 67.7 с. 7 блоков: 6 keep + 1 cut; 3 forced edge blocks (первые/последние 30 с).
  - [1-18] 0.0–59.1 keep (forced), [19-23] 60.0–84.0 cut, [24-30] 85.5–128.0 keep, [31-31] 130.0–133.0 keep, [32-33] 135.0–143.0 keep, [34-39] 145.0–173.0 keep (forced), [40-40] 175.0–178.0 keep (forced).
- `plan_cuts()`: **успех**, 58.4 с. **0 вырезок**, removed_s = 0.0. Модель не нашла вырезок в оффтопе, хотя раскадровка пометила блок [19-23] как cut. В M0 этот путь заменён детерминированным `plan_from_storyboard` (см. раздел «План»).
- Ошибок планировщика нет (оба вызова прошли валидацию).

### Шаг 2 — whisper на короткой русской речи

- Фикстура: `tests/tmp/short/short.mp4` — 55.3 с, 30 fps, 1280×720, h264 + aac (генерирована `say -v Milena` + ffmpeg).
- `transcribe()`: **успех**, 5.8 с (один вызов, без таймаута).
- 221 сегмент, total_duration = 45.7 с, gate4 = **ok** (max_ladder = 2, >10 сегментов).
- first_text = `''`, last_text = `'.'` — первая и последняя строки пустые/пунктуационные.
- VAD: `skipped(no-model)` (Silero VAD не установлен).
- **Замечание:** whisper-cli вызван с `-ml 1` (max segment length = 1 символ), поэтому вывод — 221 фрагмент по ~0.2 с каждый (слова/части слов), а не предложения. Это баг в `video_s/tools/transcribe.py` (`-ml 1`), не в фикстуре. Gate4 проходит, но транскрипт непригоден для монтажа без исправления.

### Шаг 3 — Resolve probe

- Resolve не был запущен; `open -a "DaVinci Resolve Studio"` вызван один раз.
- Опрос probe: 5 попыток, 5 с интервал. Попытки 1–4: `Resolve not running or external scripting disabled`. Попытка 5: **успех**.
- Итог: `ok=True`, reason = `project=resolve_probe fps=30.0`, elapsed ≈ 20 с.
- Проект `resolve_probe` создан в Resolve, fps = 30.0.
- Резка/рендер не запускались (по заданию).

## Живой E2E (не приёмка)

Дата: 2026-12-08. Один прогон CLI до `PLAN_APPROVED` с реальным Resolve и реальным локальным LLM. **Это не приёмка ТЗ** — исходник синтетический (color), транскрипт — статическая фикстура.

### Что сделано

- CLI (`video_s/cli.py`) теперь создаёт LLM-клиент: `base = os.environ.get("VIDEO_S_LLM_BASE", DEFAULT_BASE)`, `client = LLMClient(LLMConfig(base_url=base, model=default_model(base)))`, `llm=client` в `Pipeline`.
- `video_s/pipeline.py`: при `storyboard_fn is None and llm is None` — `PipelineError("LLM client required for storyboard")` при построении (fail-closed).
- Тест: `Pipeline(..., llm=None)` с дефолтным `storyboard_fn` падает с `PipelineError`. 103 теста, все зелёные.

### Исходник и транскрипт (синтетика)

- `tests/tmp/e2e/MONTAZ/sample.mp4` — ffmpeg color `0x1a2430`, 1280×720, 30 fps, 179.0 с (ffprobe: `r_frame_rate=30/1`, duration=179.000000).
- `work/sample/transcript/source.json` + `source.srt` — копия статической фикстуры `tests/fixtures/sample_transcript.json` (40 сегментов, ids 1..40; последний конец 178.0 с, сумма длительностей 120.0 с). Это **не** реальная транскрипция.

### Resolve

- Resolve Studio запущен (`open -a "DaVinci Resolve Studio"` один раз), probe прошёл на 3-й попытке (~10 с).
- Проект: `sample`, `timelineFrameRate` = `30.0` (проверено через scripting API после прогона).

### LLM-раскадровка (реальный вызов)

- Модель: `Inkling-2-Mini` (`http://192.168.1.122:8080/v1`).
- 7 блоков: 5 keep + 1 cut + 1 ask; 2 forced edge blocks (первые/последние 30 с).
- Cut-блок: [19-24] 60.0–88.5 с (оффтоп про кофе).
- Время шага раскадровки (LLM): ~84 с (16:14:34 → 16:15:58).

### План (детерминированный из раскадровки)

- 1 вырезка: 00:01:00.000–00:01:28.500, frames=1800-2655, removed_s = 28.5 с.
- plan sha256: `799ac0f409bfd84417c18ddc98070391827b6c23f1ae6d3e3ecc53ac726c4d92`.
- gate6: ok (cut_lines=1).

### Итог

- Финальный этап: `PLAN_APPROVED`. Гейты 1–6: ok (1: ok, 2: project=sample fps=30.0, 3: ok, 4: 40 сегментов, 5: ok, 6: ok).
- Approvals: transcript `bba8d554…`, storyboard `f8218314…`, plan `799ac0f4…`.
- Время всего CLI: 84 с; команда дошла до `PLAN_APPROVED` (отдельного exit-кода в логе нет).

### Whisper re-check (после фикса сегментации)

- Фикстура: `tests/tmp/short2/short2.mp4` — 91.6 с (чуть больше целевых 75–85 с), 30 fps, 1280×720, h264+aac; 6 пауз `[[slnc 1200]]`, greeting/filler/tangent/farewell, `say -v Milena`.
- `transcribe()`: успех, 11.0 с (один вызов, без таймаута).
- 20 сегментов (не 221 фрагмент), max 85 символов, gate4 = ok (max_ladder = 1, >10 сегментов).
- first_text = `Здравствуйте, это проверка транскрипции после исправления сегментации.`
- last_text = `Спасибо за внимание, до свидания.`
- VAD: `skipped(no-model)` (Silero VAD не установлен).
- Нет сегментов из 1 символа; first/last — полные предложения (>3 символов).

### Дисклеймер

Исходник — синтетический color-mp4, транскрипт — статическая фикстура. Это **не** приёмка ТЗ «прогон до PLAN_APPROVED на реальном файле».

### Оставшиеся блокеры

- Нет реального исходника в `/Users/mb/Movies/MONTAZ` — приёмка M0 не выполнена.
- TZ path mismatch: ТЗ говорит `Developer/Scripting`, код использует `ResolvePython/lib/modules` — расхождение зафиксировано, не исправлено (ТЗ не правим).
- Нет Silero VAD — VAD пропущен (`skipped(no-model)`).
- Фильтр галлюцинаций отложен до M1.

## Блокеры

- Нет реального исходника в `/Users/mb/Movies/MONTAZ` — приёмка M0 («прогон до PLAN_APPROVED на реальном файле») не выполнена.
- Resolve: внешнее скриптование включено (probe прошёл), но это не проверка на реальном монтаже.
- TZ path mismatch: ТЗ говорит `Developer/Scripting`, код использует `ResolvePython/lib/modules` — расхождение зафиксировано, не исправлено (ТЗ не правим).
- Нет Silero VAD — VAD пропущен (`skipped(no-model)`).
- Фильтр галлюцинаций отложен до M1.
- `-ml 1` в `transcribe.py` — исправлен (commit 3d0a25c); whisper re-check ниже.

## Честное заявление

M0 acceptance «один прогон до PLAN_APPROVED на реальном файле» **не выполнен**. Недостаёт: один реальный mp4 в `MONTAZ` + запущенный Resolve Studio с внешним скриптованием. Статический пайплайн (мок) проходит; живой LLM-планировщик работает; whisper работает (после фикса сегментации); Resolve probe проходит.

## Отклонения

- `LLMConfig(model=default_model())` из задания не собирается — `LLMConfig` требует `base_url`. Использован `LLMConfig(base_url=DEFAULT_BASE, model=default_model())`.
- Фикстура whisper: текст расширен до ~53 с (задание просило ~45–55 с); `say` поддерживает `[[slnc 1200]]`, паузы вставлены.
- Resolve probe: проект `resolve_probe` создан в Resolve (побочный эффект probe, ожидаемый).

## Следующие шаги

1. M0 real-file acceptance: положить реальный mp4 в `MONTAZ`, прогнать пайплайн до `PLAN_APPROVED`, зафиксировать числа.
2. ~~Исправить `-ml 1`~~ — сделано (commit 3d0a25c); whisper re-check в разделе «Живой E2E».
3. M1: whisper.cpp + large-v3, probe, транскрипт, двухпроходная проверка, фильтр галлюцинаций, `suggest_corrections`.
