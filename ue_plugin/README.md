# PixieBridge — плагин UE для работы Pixie с блюпринтами

Стандартный Python API Unreal Engine не умеет создавать ноды и связи в графах блюпринтов,
удалять и переименовывать переменные, задавать параметры функций и отдавать подробный лог
компиляции. PixieBridge — небольшой плагин для редактора (Editor-only), который добавляет
эти возможности. Голосовой агент Pixie обращается к нему через Python Remote Execution.

## Как устроено

```
Голос → Gemini → инструменты ue_bp_* (agent/ue_blueprint_tools.py)
            → Python Remote Execution → unreal.PixieBlueprintLibrary.execute(json) → C++
```

* Одна точка входа `execute(request_json) -> response_json` с командами `info`, `describe`,
  `read_graph`, `find_nodes`, `edit_graph`, `variables`, `functions`, `interfaces`, `compile`.
* **Защита от выдуманных имён.** Каждое имя (класс, функция, событие, пин, переменная,
  макрос) проверяется по реальным данным движка. Неизвестное имя отклоняется, а в ответе
  `hints` приходят варианты, которые существуют на самом деле.
* **Атомарность.** Пакет `edit_graph` выполняется одной транзакцией. Если хотя бы одна
  операция не прошла, весь пакет откатывается (`FAtomicEdit`): ответ содержит «rolled back», `applied: 0`.
  Команды `variables` и `functions` сначала проверяют все входные данные, а при сбое посреди работы
  тоже откатываются, поэтому «полу-созданных» функций и переменных не остаётся.
  Успешную правку можно отменить в редакторе через Ctrl+Z: это один шаг отмены. В commandlet, где нет буфера
  отмены редактора, используется собственная транзакция, и откат работает так же.
* **Подсказки при опечатках.** «PrintStrng», «BeginPaly», «SetActorLocaton» отклоняются, а в `hints`
  приходят настоящие имена (`KismetSystemLibrary.PrintString`, `ReceiveBeginPlay`, …).
* **Не зависит от языка редактора.** Заголовки нод локализованы («Событие BeginPlay»). Поэтому `read_graph`
  дополнительно отдаёт поля `function` / `event` / `variable` / `macro` / `component` с неизменными именами движка.
* Без плагина Pixie может только создавать блюпринты, работать с компонентами и свойствами,
  а также добавлять простые переменные и функции. Обо всём остальном модель честно говорит
  пользователю и предлагает установить плагин.

## Сборка (для каждой поддерживаемой версии движка)

```powershell
.\build_plugin.ps1 -EngineDir "C:\Program Files\Epic Games\UE_5.8"
```

Результат появится в `agent\ue_versions\5.8\plugin\PixieBridge`. Установщик Pixie забирает всю
папку `agent\ue_versions` (справку, рецепты и плагины всех версий) в `{app}\ue_versions`.

## Установка в проект

* Кнопкой на главном экране Pixie: выберите версию UE и нажмите «Установить плагин» — он
  скопируется в папку проекта из настроек. Перезапустите редактор.
* Голосом (запасной вариант): «Pixie, установи плагин» (`ue_bp_manage action=install_plugin`). Pixie узнаёт у UE
  версию движка и папку проекта и копирует подходящую сборку в `<Проект>\Plugins\PixieBridge`.
  После этого редактор нужно перезапустить.
* Вручную: скопируйте `agent\ue_versions\<версия>\plugin\PixieBridge` в `<Проект>\Plugins\`.

Плагин включён по умолчанию (`EnabledByDefault`). Он нужен только редактору и не попадает
в собранную игру.

## Поддержка других версий UE

Протокол JSON одинаков для всех версий. Различия между версиями API движка спрятаны
за макросом `PIXIE_UE_AT_LEAST(Major, Minor)` (`Private/PixieCommon.h`). Чтобы добавить
новую версию UE:

1. Соберите плагин скриптом `build_plugin.ps1` под этот движок.
2. Если сборка упала на изменившемся API движка, добавьте ветку `#if PIXIE_UE_AT_LEAST(...)`
   только в том месте, где ошибка.
3. Если меняется сам протокол, увеличьте `Pixie::ApiVersion`.

Сейчас в коде учтены различия UE 5.0 / 5.1+ (`PC_Real`, `FindFirstObject`, `FTopLevelAssetPath`,
`ImportText_InContainer`). Основная целевая версия — 5.8.

## Тесты

Автотесты запускают настоящий редактор UE без окна (commandlet) и вызывают инструменты Pixie так же, как
их вызывает Gemini. Подробности и чек-лист проверки в живом редакторе: [TESTING.md](TESTING.md).

```powershell
.\Tests\run_tests.ps1 -EngineDir "D:\UE_5.8" -Dev       # быстрая инкрементальная сборка из исходников + тесты
.\Tests\run_tests.ps1 -EngineDir "D:\UE_5.8" -Build     # пакетная сборка (как у пользователей) + тесты
.\Tests\run_tests.ps1 -EngineDir "D:\UE_5.8" -NoPlugin  # поведение Pixie без плагина
```

## Формат edit_graph (кратко)

```json
{"cmd":"edit_graph","blueprint":"/Game/BP/BP_Door","graph":"EventGraph","ops":[
  {"op":"add_node","ref":"ev","kind":"component_event","component":"Trigger","event":"OnComponentBeginOverlap"},
  {"op":"add_node","ref":"open","kind":"call_function","function":"self.OpenDoor"},
  {"op":"connect","from":"ev.then","to":"open.execute"}
]}
```

Виды нод: `call_function`, `event`, `custom_event`, `component_event`, `variable_get`,
`variable_set`, `branch`, `sequence`, `cast`, `macro`, `self`, `make_struct`, `break_struct`,
`input_key`, `spawn_actor`, `call_dispatcher`, `bind_dispatcher`, `comment`.

Операции: `add_node`, `connect`, `disconnect`, `set_pin`, `remove_node`, `move_node`, `set_comment`.
