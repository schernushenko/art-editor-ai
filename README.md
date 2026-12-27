# Kodik Image Studio

Настольное приложение на Python для генерации изображений через KodikRouter.
Референсы передаются в `input_references` как JSON-объекты
`{"type": "image_url", "image_url": {"url": "<URL или data-URI>"}}`;
endpoint редактирования изображений не используется.

## Структура проекта

```text
art-editoi-ai/
├── main.py
├── requirements.txt
├── README.md
├── core/
│   ├── __init__.py
│   ├── api_client.py
│   ├── models.py
│   └── storage.py
├── ui/
│   ├── __init__.py
│   └── main_window.py
├── utils/
│   ├── __init__.py
│   └── images.py
└── workers/
    ├── __init__.py
    └── generation_worker.py
```

Файлы результатов и `history.json` создаются в каталоге данных пользователя
приложения (обычно `%APPDATA%/KodikImageStudio/Kodik Image Studio/` в Windows).

## Запуск

Требуется Python 3.10 или новее.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python main.py
```

В Linux/macOS активация окружения выполняется командой
`source .venv/bin/activate`.

## API Key KodikRouter

Получите API Key в личном кабинете KodikRouter и вставьте его в поле **API Key**.
Для вызова используется `Authorization: Bearer <ключ>`. При необходимости
включите **Запомнить ключ**: приложение сохранит его в QSettings в виде Base64.
Это только обратимая обфускация, не криптографическое шифрование; для общей или
недоверенной учётной записи Windows не сохраняйте ключ.

По умолчанию используется `https://api.kodikrouter.ru/v1`. Генерация отправляет
`POST /images/generations`; запросы выполняются в фоновом потоке, таймаут — 600
секунд. Пока приложение ожидает ответ, интерфейс показывает прошедшее время.
При таймауте новый запрос остается заблокированным до явного сброса ожидания,
поскольку сервер мог продолжить обработку. Результаты сохраняются в `output/`,
а последние 20 записей — в
`history.json` каталога данных приложения.
