# AgentCore Bridge 0.1.0

Компонент запускается отдельно от обычного Connector. Для M09 допускается
синтетический проект development/test и закреплённая Hermes 0.21.5.
Используйте доверенную копию исходников и Python-окружение Hermes.
Настроенный в примере порт принимает только синтетические HTTP-ответы
в loopback. Нативный адаптер создаёт чистый временный профиль на задачу.

Разверните архив на Linux под выделенной учётной записью оператора.
Отдельный каталог состояния должен быть недоступен другим пользователям.
Команды из корня распакованного архива:

```sh
python3 -m connector.hermes.bridge.worker --root ./bridge-state install
python3 -m connector.hermes.bridge.worker --root ./bridge-state diagnose
python3 -m connector.hermes.bridge.worker --root ./bridge-state enroll
python3 -m connector.hermes.bridge.worker --root ./bridge-state start
python3 -m connector.hermes.bridge.worker --root ./bridge-state status
python3 -m connector.hermes.bridge.worker --root ./bridge-state stop
python3 -m connector.hermes.bridge.worker --root ./bridge-state uninstall
```

После install укажите адрес AgentCore, путь к Python и закреплённым исходникам
Hermes. Для HTTP AgentCore используйте `synthetic_loopback` только в локальном
тесте. Enroll читает одноразовое приглашение из скрытого ввода. После запуска
назначьте роли в **AI Agents**. Диагностика проверяет совместимость без
модельного вызова. Для фонового запуска используйте пользовательский
менеджер служб Linux с ограниченными правами. Если процесс аварийно завершился,
проверьте его отсутствие перед очисткой файла `worker.lock`. Задание с
неизвестным исходом не выдаётся повторно.

Для профиля с корпоративными данными требуются отдельно подтверждённые
границы ОС, сетевые разрешения и бюджетные возможности. Текущий адаптер
обрабатывает только синтетические задачи. Ключ AgentCore не передаётся
дочернему процессу Hermes.
