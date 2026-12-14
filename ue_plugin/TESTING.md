# PixieBridge: тесты и проверка в живом редакторе

## 1. Автотесты (commandlet, без окна)

`Tests\run_tests.ps1` создаёт пустой проект в `Tests\.work` и запускает
`UnrealEditor-Cmd.exe -run=pythonscript`. Внутри редактора выполняется `Tests\ue_tests\pixie_bridge_tests.py`.

Скрипт вызывает **настоящие инструменты Pixie** (`agent/ue_blueprint_tools.py`, `run_tool(name, args)`) с тем же
кодом-обёрткой, что и при Remote Execution. Отличие одно: код выполняется в том же процессе, а не уходит по сокету.
Поэтому проверяется вся цепочка «аргументы Gemini → Python → JSON → C++ → граф → ответ модели».

```powershell
cd ue_plugin\Tests
powershell -ExecutionPolicy Bypass -File run_tests.ps1 -EngineDir "D:\UE_5.8" -Dev       # инкрементальная dev-сборка (~1-3 мин)
powershell -ExecutionPolicy Bypass -File run_tests.ps1 -EngineDir "D:\UE_5.8" -Build     # пакет BuildPlugin, как у пользователей
powershell -ExecutionPolicy Bypass -File run_tests.ps1 -EngineDir "D:\UE_5.8" -NoPlugin  # что делает Pixie без плагина
powershell -ExecutionPolicy Bypass -File run_tests.ps1 -EngineDir "D:\UE_5.8" -Dev -Filter graph_   # часть тестов
```

* Код выхода равен числу упавших тестов. Подробности лежат в `Tests\.work\results.json`, лог редактора — в `Tests\.work\*.log`.
* Если редактор упал посреди теста, в `results.json` записано поле `running` с именем этого теста.
* Нужны установленный UE и Visual Studio (C++). Пользователям Pixie это **не нужно**: они получают готовые бинарники.

Что покрыто (32 теста: 27 с плагином и 5 без него):

| Область | Тесты |
|---|---|
| Протокол | неверный JSON, неизвестная команда, несуществующий BP, версия API |
| Переменные | 9 типов с умолчаниями (float…map), неверный тип, неверное значение («many» для int → переменная НЕ создаётся), занятое имя, rename/flags/remove |
| Поиск нод | print string, delay, branch, begin play, set timer, line trace, get player character, for each loop |
| Правка графа | BeginPlay→Print, повторное использование события, **атомарный откат**, `atomic=false`, выдуманные имена, **подсказки при опечатках**, несовместимые типы, Branch+bool+Set, disconnect/set_pin/move/comment/remove, InputKey/DoOnce/Sequence/Jump/Delay/Comment, Cast/SpawnActor/Make-Break struct, ошибки компиляции в ответе |
| Функции | полный цикл add→params→граф→rename→remove, **неудачный add ничего не оставляет**, custom event + dispatcher, override, новые страницы EventGraph |
| Прочее | компоненты + OnComponentBeginOverlap, duplicate/reparent, сохранение на диск |
| Без плагина | создание BP и компонентов работает; графы честно объясняют, что нужен плагин; простые переменные работают, сложные отклоняются |

## 2. Живые тесты в полном редакторе (`-Live`, без окна)

```powershell
powershell -ExecutionPolicy Bypass -File run_tests.ps1 -EngineDir "D:\UE_5.8" -Dev -Live
```

Запускается полный редактор (`-ExecutePythonScript`, `-NullRHI`): в отличие от commandlet, у него есть
буфер отмены. Скрипт `Tests\ue_tests\pixie_live_tests.py` вызывает инструменты так же, как диспетчер
`main.py` (журнал действий → заголовок «Pixie #N» → одна транзакция редактора на вызов) и проверяет:

| Область | Что проверяется |
|---|---|
| Старые инструменты | spawn, list, info, select/selection, teleport, label, свойство компонента, attach, duplicate, delete, компоненты, контекст проекта |
| Отмена | каждый вызов — один шаг «Pixie #N»; undo/redo последней команды; **отказ**, если пользователь правил после Pixie (его правка цела) |
| Откат | упавший скрипт откатывается и не оставляет записей ни в undo, ни в redo |
| Проверка кода | выдуманный API → скрипт не запускается, в ответе реальные имена; рабочий код выполняется; синтаксис; `ue_api_lookup` |
| Материалы | создание, граф (параметры, Multiply, выходы материала), чтение, ошибки без изменений, откат при сбое применения, отмена, Material Instance |
| Enhanced Input | Input Action, Mapping Context, клавиши (и неверная клавиша), отмена привязки, нода `enhanced_input` в Blueprint + компиляция |
| Рецепты | рецепты с пометкой «Проверено тестом» выполняются целиком; остальные фрагменты проверяются на существование API |

Редактор может упасть при выходе (`quit_editor` в -NullRHI): результаты пишутся до этого.

## 3. Что автотесты НЕ проверяют (нужен живой редактор с окном)

1. **Python Remote Execution** (сокет между Pixie и редактором): тесты выполняют тот же текст скрипта в процессе редактора.
2. **Ctrl+Z в окне редактора** руками (сам механизм отмены проверяется тестами `-Live`).
3. **Открытый редактор блюпринта:** граф должен обновляться на экране без переоткрытия.
4. **Проект без C++ (Blueprint-only)** и установка кнопкой с главного экрана Pixie.
5. **Голос и Gemini Live:** понимает ли модель задачу и правильно ли выбирает инструменты.

## 4. Чек-лист проверки в живом UE 5.8 (примерно 20 минут)

### Подготовка
- [ ] Новый проект **Blueprint → Blank** (без C++), закройте редактор.
- [ ] В Pixie на главном экране выберите **UE 5.8**, укажите проект и нажмите **«Установить плагин»**.
      Статус должен стать «установлен».
- [ ] Откройте проект. Окно «Missing modules / rebuild» появиться **не должно**.
      Если оно появилось, пришлите `Saved\Logs\<Проект>.log`.
- [ ] Edit → Plugins → найдите **PixieBridge**: он включён.
- [ ] Edit → Project Settings → Plugins → Python: включён **Enable Remote Execution**.
- [ ] Output Log, вкладка Python, введите `unreal.PixieBlueprintLibrary.execute('{"cmd":"info"}')`.
      Ответ должен содержать `"ok": true` и `"api": 2`.

### Голосовые сценарии (говорите Pixie)
| # | Фраза | Ожидаемый результат |
|---|---|---|
| 1 | «Создай блюпринт актора BP_Door в папке Blueprints» | Ассет появился |
| 2 | «Добавь в BP_Door переменную Health типа float, по умолчанию 100» | В My Blueprint → Variables есть Health = 100 |
| 3 | «Когда игра начинается, пусть BP_Door пишет на экран Hello» | В EventGraph: BeginPlay → Print String("Hello"), компиляция зелёная |
| 4 | Откройте BP_Door и **не закрывайте**, затем скажите «Добавь задержку 2 секунды перед Print» | Граф обновился на экране, без переоткрытия |
| 5 | Нажмите **Ctrl+Z** один раз | Отменилась вся последняя правка Pixie целиком (одним шагом) |
| 6 | «Добавь переменную Lives типа int со значением много» | Pixie переспрашивает или сообщает ошибку; переменная Lives **не появилась** |
| 7 | «Вызови функцию PrintStrng» (с опечаткой) | Pixie использует PrintString (из подсказки) или переспрашивает; нод с выдуманными именами нет |
| 8 | «Добавь Box Collision Trigger и при входе в него печатай Open» | Компонент Trigger, событие On Component Begin Overlap (Trigger) → Print |
| 9 | «Создай функцию Heal с параметром Amount float, которая прибавляет Amount к Health» | Функция Heal с графом Get Health + Amount → Set Health, компиляция зелёная |
| 10 | «Удали функцию Heal» | Pixie **переспрашивает** перед удалением |
| 11 | Нажмите Play | Hello на экране; при входе в триггер — Open |

### Проверка отката в живом редакторе (важно)
- [ ] Output Log → Python:
  ```python
  import json, unreal
  r = unreal.PixieBlueprintLibrary.execute(json.dumps({"cmd":"edit_graph","blueprint":"/Game/Blueprints/BP_Door","graph":"EventGraph",
      "ops":[{"op":"add_node","ref":"b","kind":"branch"},{"op":"connect","from":"b.then","to":"b.NoSuchPin"}]}))
  print(r)
  ```
  В ответе есть `rolled back` и `"applied": 0`; на графе **нет** новой ноды Branch; в Edit → Undo History
  **не появилось** новой записи.
- [ ] То же самое с `"debug_private_undo": true` в запросе. Результат должен быть тем же
      (проверяется запасной путь отката).

### Что прислать при проблеме
`<Проект>\Saved\Logs\<Проект>.log`, лог Pixie и текст ответа инструмента (видно в окне Pixie).
