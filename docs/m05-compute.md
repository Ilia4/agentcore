# M05. Compute Engine

`POST /api/v1/tools/{id}/versions/{version}/execute` принимает `task_id`,
`idempotency_key`, `parameters`, `expected_digest` и необязательный список
`input_artifacts`. Три учебных пакета принимают строки таблиц в JSON.
Непустой список файлов отклоняется. Агенту нужен `tools:execute`.
Запуски из Playground требуют сессию admin или reviewer и CSRF.

Приём сверяет точную активную версию, владельца, проект, SHA-256, разрешения
и входную схему. Новая запись возвращает 202. Повтор в области владельца,
проекта и агента возвращает прежнее исполнение с 200. Изменённый запрос
с тем же ключом возвращает 409. Параметры передаются только из синтетических
наборов. Значения ресурсов и результатов до измерения остаются null.

`GET /api/v1/executions` поддерживает фильтры по состоянию, задаче, проекту,
инструменту, версии и источнику. `GET /api/v1/executions/{id}` читает запись.
`POST /api/v1/executions/{id}/cancel` отменяет незавершённое задание. Агент
читает только собственные исполнения. Пользователь видит записи своего владельца.

Доверенные пакеты проходят отдельную проверку перед запуском. Режим нового кода
заблокирован до подтверждения отдельной среды. [Модель угроз](m05-threat-model.md)

## Runner Protocol v1

Worker подготавливает проверенный `main.py` из Registry в отдельном временном
каталоге. Фиксированный загрузчик Python запускается отдельным процессом с
`-I -S -B` и получает через stdin строку UTF-8 JSON
`{"version":1,"parameters":{...}}`. Команда не зависит от ввода пользователя.
Из окружения передаются только путь временного каталога и системный
`SYSTEMROOT` на Windows.

Stdout предназначен для одного JSON-ответа с результатом и измеренным
процессорным временем. Обычный вывод Python перемещается в stderr.
Worker читает потоки порциями и прерывает запуск при превышении 128 KiB stdout
или 16 KiB stderr. Сохраняются только проверенные данные и стабильный код
ошибки. Время контролируется родителем. На Linux дочерняя группа запускается
в отдельной сессии, на Windows — в Job Object. При завершении группа
уничтожается, временный каталог удаляется.

## Очередь и отмена

Квитанция исполнения и задание worker создаются одной транзакцией. PostgreSQL
защищает квоты проекта, а `SKIP LOCKED` и lease обеспечивают конкурентный захват.
Отдельный advisory lock удерживает слот до завершения группы процессов.
По умолчанию доступны два слота, до восьми ожидающих или выполняющихся
заданий на агента и до 24 на проект. Срок от постановки до завершения ограничен
пятью минутами, время процесса дополнительно ограничивает манифест.

Ожидающий запуск после отзыва, отключения или смены активной версии
получает безопасную ошибку, а код пакета не запускается. Выполняющийся
запуск прекращается при ближайшей проверке доступа. Worker проверяет lease,
состояние инструмента и право доступа ещё раз перед записью результата.
Ручная отмена может стать видимой раньше, чем worker завершит дочернюю группу.
У каждой записи одна попытка. После смерти worker запись завершается
с ошибкой или по deadline, без повторного запуска. Протокол не обещает
однократного выполнения при произвольных сбоях.

## История и срок хранения

История хранит идентификаторы владельца, проекта, агента, задачи, инструмента
и задания worker. Время в очереди и полная длительность вычисляются по
серверным отметкам. Длительность работы runner измеряется монотонными часами.
Если worker потерян, длительность и использование ресурсов остаются null.
Пиковая память пока не измеряется.

Счётчик Skills учитывает записи точной версии с измеренной длительностью
runner. Событие внешнего агента `tool.executed` хранится отдельно и счётчик
не увеличивает. Детальная запись возвращает до 50 ссылок
`related_model_call_ids` по тем же агенту, проекту и задаче при наличии
телеметрии. Связь позволяет исследовать расход задачи. Экономия токенов
не рассчитывается, отсутствие связанных измерений представлено как null.

Параметры и результаты хранятся до 24 часов по умолчанию
(`AGENTCORE_EXECUTION_PAYLOAD_HOURS`). После срока API скрывает результат.
Периодически запускайте `python -m agentcore.artifacts.cleanup --limit 100`
для удаления параметров и результатов завершённых запусков из PostgreSQL.
Квитанции, замеры, ошибки и защита от повторов сохраняются. Очистка выполняется
по расписанию оператора, stdout и stderr в журналы приложения не попадают.

## Playground

Откройте пункт Playground или ссылку у доступной версии в Skills. Выберите
инструмент и версию. В реестре каждой позиции доступна одна активная версия.
Манифест задаёт поля простой формы и условные примеры. Для сложных объектов
доступен JSON-редактор. Интерфейс проверяет синтаксис, API проверяет всю
JSON Schema. Ввод предназначен для синтетических табличных данных.

После запуска интерфейс опрашивает API и обновляет историю. Ожидающий или
выполняющийся запуск можно отменить. Обычно результат можно скопировать в
JSON. Для clipboard браузеру требуется защищённый контекст или localhost.

## Локальный запуск

1. Выполните `uv sync --locked` в корне. Нужен отдельный локальный PostgreSQL.
   Создайте `.env` по `.env.example` и установите локальные значения
   `AGENTCORE_DATABASE_URL`, `AGENTCORE_ENVIRONMENT=development`,
   `AGENTCORE_REGISTRY_FIXTURE_MODE=true`, `AGENTCORE_EXECUTION_MODE=trusted_fixture`.
2. Подготовьте схему, локальную учётную запись и каталог.

   ```text
   uv run --env-file .env alembic upgrade head
   uv run --env-file .env alembic check
   uv run --env-file .env python -m agentcore.identity.bootstrap admin
   uv run --env-file .env python -m agentcore.registry.seed --apply --owner admin --project synthetic-tools
   ```

   Если локальный администратор уже создан, используйте его имя в `--owner`.

3. Запустите API и worker в отдельных терминалах.

   ```text
   uv run --env-file .env uvicorn agentcore.main:create_app --factory --host 127.0.0.1 --no-access-log
   uv run --env-file .env python -m agentcore.jobs.worker
   ```

4. В `frontend/` выполните `npm ci`, затем `npm run dev`. Откройте адрес
   Vite, войдите под локальным администратором и выберите Playground.
   Проверка готовности API доступна по `http://127.0.0.1:8000/health/ready`.

## Вызов трёх инструментов

Получите ключ синтетического агента для проекта `synthetic-tools` со scopes
`tools:search` и `tools:execute` через одноразовое приглашение. Передайте его
терминалу через `AGENTCORE_SYNTHETIC_KEY`.
[Подключение через Gateway](m02-gateway.md)

Пример для PowerShell ищет точную версию, получает её digest и публикует
запуск для каждого синтетического набора. Свежий ключ идемпотентности задаётся
на новое вычисление. Для повтора отправьте тот же запрос с тем же ключом.

```powershell
$api = 'http://127.0.0.1:8000/api/v1'
$headers = @{ Authorization = "Bearer $env:AGENTCORE_SYNTHETIC_KEY" }
$cases = [ordered]@{
    aggregate_table = '{"rows":[{"zone":"S","qty":9},{"zone":"S","qty":-2}],"group_by":["zone"],"value_column":"qty","operation":"sum"}'
    compare_columns = '{"left":[{"id":"A","qty":14.05}],"right":[{"id":"A","qty":14}],"keys":["id"],"left_value":"qty","right_value":"qty","tolerance":0.05}'
    merge_tables = '{"left":[{"id":"A","qty":2},{"id":"B","qty":9}],"right":[{"id":"A","price":10},{"id":"C","price":3}],"left_keys":["id"],"right_keys":["id"],"how":"full"}'
}

foreach ($name in $cases.Keys) {
    $query = @{ query = $name } | ConvertTo-Json
    $found = Invoke-RestMethod "$api/tools/search" -Method Post -Headers $headers -ContentType 'application/json' -Body $query
    $hit = $found.items | Where-Object { $_.tool_id -eq $name -and $_.version -eq '1.0.0' } | Select-Object -First 1
    if (-not $hit) { throw "Required version is unavailable: $name" }
    $exact = "$api/tools/$($hit.id)/versions/$($hit.version)"
    $tool = Invoke-RestMethod $exact -Headers $headers
    $body = @{
        task_id = [guid]::NewGuid().ToString()
        idempotency_key = [guid]::NewGuid().ToString()
        expected_digest = $tool.digest
        parameters = ConvertFrom-Json -AsHashtable $cases[$name]
    } | ConvertTo-Json -Depth 15
    $receipt = Invoke-RestMethod "$exact/execute" -Method Post -Headers $headers -ContentType 'application/json' -Body $body
    "$name $($receipt.execution_id)"
}
```

Получите статус и результат запросом
`Invoke-RestMethod "$api/executions/$executionId" -Headers $headers`, где
`$executionId` — соответствующая квитанция. Эталон агрегации для зоны S равен
`"7.00"`. При сверке разница `"0.05"` входит в допуск `0.05`.
Полное объединение даёт три строки, для B правая сторона равна null,
для C левая сторона равна null.

## Проверки

| Проверка | Как воспроизвести |
|---|---|
| Интеграция вычислений, права, очередь и историю | Задайте `AGENTCORE_TEST_DATABASE_URL` для отдельной БД с суффиксом `_test`. Выполните `uv run --locked pytest`. |
| Миграции и проверка метаданных PostgreSQL | `uv run --env-file .env alembic upgrade head`, затем `uv run --env-file .env alembic check` |
| Тесты исходных функций трёх ручных пакетов | `uv run --locked python -B -m pytest -p no:cacheprovider --import-mode=importlib tools/fixtures` |
| UI | В `frontend/` выполните `npm run check`, `npm run typecheck`, `npm run test`, `npm run build`. |
| Контракт API | `uv run --locked python scripts/export_openapi.py`. [OpenAPI M05](openapi-m05.json) |

Проверки запуска используют только ручные синтетические инструменты и
диагностические программы. Изоляция файловой системы и сети, запрет host mounts
и доступа к production, гостевой non-root, read-only образ и принудительные
лимиты CPU, RAM, PID и диска требуют отдельного тестового вычислителя.
[Модель угроз и статус проверок](m05-threat-model.md)
