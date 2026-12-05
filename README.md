# Рекомендательная система для интернет-магазина (e-commerce RecSys)

Сквозной прототип ML-системы рекомендаций товаров: подготовка реального лога событий →
двухэтапная модель (ALS + item-to-item + ранжирование) → офлайн-метрики → микросервисный
API с онлайн-контекстом → Docker → интеграционные тесты → отчёт.

Проект построен по мотивам референсного репозитория **mle-pr-final** (Спринт 3) и доведён до
воспроизводимого состояния: все зависимости, данные и проверки работают локально, без облачных
бакетов и без доступа к PyPI.

| | |
| :--- | :--- |
| **Задача** | ранжирование товаров-кандидатов под целевое действие `addtocart` |
| **Данные** | REES46 eCommerce behavior, октябрь 2019 (реальный лог, 3 дня, 131 763 события) |
| **Модель** | implicit ALS → кандидаты; item-to-item; логистический ранкер на 14 признаках |
| **Качество** | Precision@10 **0.098** (baseline 0.042), Recall@10 **0.666**, NDCG@10 **0.465** |
| **Сервис** | 4 HTTP-сервиса (main / offline / events / features), blending 2:1, fallback |
| **Хранилище** | CSV-артефакты + PostgreSQL: 4 таблицы, 145 476 строк (S3 не используется) |
| **Проверки** | 7 интеграционных тестов, Docker Compose, Prometheus, healthcheck, загрузка в БД |
| **Стек** | Python 3.10+, NumPy, pandas (только офлайн), stdlib HTTP, Docker |

---

## Содержание

1. [Задача и метрики](#1-задача-и-метрики)
2. [Данные](#2-данные)
3. [Архитектура](#3-архитектура)
4. [Алгоритмы](#4-алгоритмы)
5. [Результаты](#5-результаты)
6. [Быстрый старт](#6-быстрый-старт)
7. [API](#7-api)
8. [Docker](#8-docker)
9. [PostgreSQL](#9-postgresql-хранилище-рекомендаций)
10. [Тесты](#10-тесты)
11. [Структура проекта](#11-структура-проекта)
12. [Конфигурация](#12-конфигурация)
13. [Отличия от референса](#13-отличия-от-референса)
14. [Ограничения и развитие](#14-ограничения-и-развитие)
15. [Артефакты и отчёт](#15-артефакты-и-отчёт)

---

## 1. Задача и метрики

Интернет-магазин с многокатегорийным каталогом. Нужно для каждого пользователя упорядочить
товары так, чтобы в начале оказались те, которые он с наибольшей вероятностью добавит в корзину.

* **Целевое действие**: `addtocart`. Просмотр (`view`) — слабый сигнал интереса, покупка
  (`transaction` / `purchase`) исключается из обучения: купленный товар не рекомендуют повторно.
* **Формулировка**: top-k рекомендации для пользователя; оценивается качество первых 10 позиций.
* **Метрики**:
  * `Precision@10` — доля релевантных среди первых 10 (что видит пользователь);
  * `Recall@10` — какая доля намерений пользователя накрыта (полнота);
  * `NDCG@10` — качество порядка, а не только факта попадания;
  * `Coverage@10` — доля каталога, попавшая в выдачу хотя бы одного пользователя (разнообразие).

Метрики считаются на отложенном временном отрезке (holdout), который не участвовал ни в обучении,
ни в подборе признаков.

## 2. Данные

### Источник

**REES46 «eCommerce behavior data from multi-category store», октябрь 2019** — публичный
индустриальный лог:

* Kaggle: <https://www.kaggle.com/datasets/mkechinov/ecommerce-behavior-data-from-multi-category-store>
* зеркало Hugging Face: <https://huggingface.co/datasets/jin-ying-so-cute/ecommerce-user-behavior-data>

Исходные колонки: `event_time, event_type, product_id, category_id, category_code, brand, price,
user_id, user_session`; типы событий — `view`, `cart`, `purchase`.

Полный файл за октябрь — 3,7 ГБ и 42,4 млн событий. Для воспроизводимости на одном CPU скрипт
[`recsys/download_real_data.py`](recsys/download_real_data.py) забирает **начало файла
HTTP Range-запросом** (файл хронологический) и конвертирует непрерывный отрезок в схему
референсного репозитория:

```text
data/raw/events.csv                   timestamp (ms), visitorid, itemid, event, transactionid
data/raw/item_properties_part1/2.csv  timestamp, itemid, property, value  (categoryid, price, brand, available)
data/raw/category_tree.csv            categoryid, parentid
```

Отображение: `cart → addtocart`, `purchase → transaction`; категории восстанавливаются из
`category_code` (`electronics.smartphone` → родитель `electronics`), цена берётся из лога,
признака `available` в датасете нет — он выставляется в 1.

### Используемый срез

| Параметр | Значение |
| :--- | :--- |
| Окно | 01.10.2019 – 03.10.2019 (первые ~250 МБ исходного файла) |
| События в окне | 1,77 млн |
| Когорта после подвыборки | 3 000 пользователей, 1 156 товаров, 131 763 события |
| Доля view / addtocart / transaction | 93,2 % / 4,0 % / 2,8 % |

**Подвыборка без утечек.** Когорта выбирается только по первым 70 % окна («прошлое»): товары —
не менее 12 взаимодействий (топ-1500), пользователи — не менее 8 взаимодействий (топ-3000).
Поэтому у каждого оставшегося пользователя есть история в train.

### Разбиение

Строго временное (Temporal Split), три непересекающихся периода:

| Период | Граница | Назначение |
| :--- | :--- | :--- |
| train | до 2019-10-02 06:50 | обучение ALS, популярность, статистики товаров |
| labels | до 2019-10-02 11:43 | supervised-выборка для ранкера (кандидаты + метки) |
| eval | после 2019-10-02 11:43 | только финальная оценка |

Размеры: train / labels / eval = **92 234 / 19 762 / 19 767** событий.

Случайное разбиение здесь неприменимо: оно помещает будущие взаимодействия в обучение
(Data Leakage) и завышает метрики. Дополнительно контролируется, что популярность и статистики
товаров считаются только на train, а eval не используется нигде, кроме оценки.

## 3. Архитектура

![Архитектура](reports/architecture.png)

### Офлайн-контур

`recsys/offline_pipeline.py` — идемпотентный пайплайн (~55 с на одном ядре):

1. загрузка локальных CSV, построение каталога (категория, родитель, доступность, цена);
2. очистка лога: фильтрация редких пользователей/товаров, удаление `transaction`,
   перевод событий в неявный рейтинг (`view = 0.1`, `addtocart = 1.0`), кодирование id;
3. временное разбиение train / labels / eval;
4. baseline — топ-100 товаров по числу добавлений в корзину;
5. ALS на train + косинусная близость товаров по item-факторам;
6. кандидаты (100 ALS + 40 популярных на пользователя) и обучение ранкера на labels;
7. переобучение ALS на train + labels, генерация рекомендаций, оценка на eval;
8. сохранение артефактов в `fastapi_service/recommendations/`.

### Онлайн-контур

Четыре HTTP-сервиса (в Docker — четыре контейнера):

| Сервис | Порт | Ответственность | Данные |
| :--- | :--- | :--- | :--- |
| `main` (API Gateway) | 8000 | приём запросов, blending, fallback, метрики | локальный кэш топа |
| `offline` | 8001 | персональные и дефолтные рекомендации | `personal_recs.csv`, `default_recs.csv` |
| `events` | 8002 | онлайн-история пользователя | JSONL-журнал |
| `features` | 8003 | похожие товары (item-to-item) | `similar_items.csv` |

Поток запроса: gateway валидирует параметры → запрашивает историю и офлайн-рекомендации →
для последних событий получает похожие товары → смешивает онлайн/офлайн в пропорции 2:1 с
дедупликацией и исключением текущей сессии → возвращает список `item_id` со служебными полями
`source`, `online_events`, `degraded`.

## 4. Алгоритмы

### Baseline: топ популярных

Один и тот же список для всех: топ-100 по числу `addtocart` в train. Не персонализирует, но даёт
нижнюю границу качества и служит фолбэком для «холодных» пользователей.

### ALS (implicit feedback)

Матричная факторизация с весами уверенности (Hu–Koren–Volinsky), реализована на NumPy
([`recsys/recsys_lib/als.py`](recsys/recsys_lib/als.py)):

```text
x_u = (Yᵀ C_u Y + λI)⁻¹ Yᵀ C_u p_u,   C_u = I + α · R_u
```

где `R_u` — неявные рейтинги пользователя, `p_u` — бинаризованные предпочтения.
Параметры: 24 фактора, 8 итераций, α = 40, λ = 0.08, seed = 42.

### Item-to-item

Косинус между item-факторами ALS; для каждого товара хранятся 20 ближайших соседей
(23 120 пар). Используется онлайн-выдачей и как признак ранкера.

### Ранжирование (второй этап)

Логистическая регрессия с L2 и перевесом положительного класса; обучение на 171 770 парах
«пользователь–товар» (доля положительных 0,23 %). Заменяет CatBoost из референса (пакет
недоступен без PyPI), интерфейс `fit` / `predict_proba` сохранён.

14 признаков и их важность (|стандартизованный вес|):

| Признак | Вес | Смысл |
| :--- | ---: | :--- |
| `user_activity` | 1.377 | активность пользователя (log числа событий) |
| `i2i_max` | 1.102 | максимальная близость к истории пользователя |
| `item_carts` | 1.035 | популярность товара по корзинам |
| `i2i_last` | 0.619 | близость к последнему событию (свежесть контекста) |
| `popularity_rank` | 0.457 | перцентиль в популярностном рейтинге |
| `category_affinity` | 0.262 | интерес пользователя к категории товара |
| `parent_affinity` | 0.181 | интерес к родительской категории |
| `als_score` | 0.179 | нормированный скор матричной факторизации |
| `item_views` | 0.106 | просмотры товара |
| `i2i_mean_top3` | 0.089 | средняя близость по трём лучшим соседям |
| `als_rank_pct` | 0.078 | позиция кандидата в ALS-ранжировании |
| `price_z` | 0.073 | нормированная цена |
| `item_ctr` | 0.028 | конверсия view → addtocart |
| `available` | 0.000 | доступность (в датасете отсутствует, всегда 1) |

## 5. Результаты

Holdout-период, 257 пользователей с целевыми событиями:

| Модель | Precision@10 | Recall@10 | NDCG@10 | Coverage@10 |
| :--- | ---: | ---: | ---: | ---: |
| Baseline (топ популярных) | 0.0416 | 0.2887 | 0.1477 | 0.0086 |
| ALS + популярные кандидаты | 0.0938 | 0.6419 | 0.4473 | 0.4161 |
| **ALS + i2i + ранкер** | **0.0980** | **0.6658** | **0.4648** | 0.3538 |

Относительно baseline двухэтапная схема даёт **×2,4** по Precision@10, **×2,3** по Recall@10 и
**×3,1** по NDCG@10. Ранкер добавляет к чистому ALS +4,5 % Precision@10 и +3,9 % NDCG@10 за счёт
признаков, недоступных матричной факторизации (свежесть контекста, категорийная близость,
популярность, цена).

Coverage@10 показывает ожидаемый компромисс: baseline покрывает 0,9 % каталога, ALS — 41,6 %,
двухэтапная схема — 35,4 %. Ранкер концентрирует выдачу на более релевантных товарах, снижая
разнообразие; при необходимости разнообразие повышается штрафом за повторяющиеся категории.

Все параметры и метрики сохраняются в [`recsys/artifacts/metrics.json`](recsys/artifacts/metrics.json).

## 6. Быстрый старт

### Требования

* Python 3.10+ (проверено на 3.12);
* `numpy`, `pandas` — только для обучения; сервису сторонние пакеты не нужны;
* ~1 ГБ свободного места, интернет — только для загрузки данных.

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
source .venv/bin/activate
pip install numpy pandas
```

### 1. Загрузка реальных данных

```bash
python recsys/download_real_data.py
```

Скачивает первые ~250 МБ файла за октябрь 2019 (HTTP Range), конвертирует окно в `data/raw/`
и печатает статистику. Файл кэшируется в `data/source/`, повторный запуск его переиспользует.

Без сети доступен синтетический фолбэк с той же схемой:

```bash
python recsys/local_data_generator.py
```

### 2. Обучение и артефакты

```bash
python recsys/offline_pipeline.py
```

≈55 секунд: ALS (два обучения), кандидаты, ранкер, метрики, артефакты в
`fastapi_service/recommendations/` и `recsys/artifacts/`.

Опционально: те же таблицы можно загрузить в PostgreSQL (раздел 9) и позже выгрузить обратно
в CSV командой `python postgres_scripts/load_table.py --table-name candidates_ranked`.

### 3. Запуск сервисов

```bash
python fastapi_service/run_local.py            # Ctrl+C для остановки
python fastapi_service/run_local.py --check    # только health-check
```

Порты: main — 8000, offline — 8001, events — 8002, features — 8003.

### 4. Проверка

```bash
curl "http://127.0.0.1:8000/healthy"
python fastapi_service/test_service.py -v      # 7 тестов, ~40 с
```

## 7. API

| Метод и путь | Параметры | Назначение |
| :--- | :--- | :--- |
| `POST /recommendations` | `user_id`, `k` | смешанная выдача (основной эндпоинт) |
| `POST /recommendations_offline` | `user_id`, `k` | только офлайн-рекомендации |
| `POST /recommendations_online` | `user_id`, `k`, `num_events` | похожие товары по последним событиям |
| `POST /put` | `user_id`, `item_id` | добавить событие в онлайн-историю (:8002) |
| `POST /get` | `user_id`, `k` | прочитать онлайн-историю (:8002) |
| `POST /similar_items` | `item_id`, `k` | похожие товары (:8003) |
| `GET /healthy` | — | статус всех сервисов |
| `GET /stats` | — | счётчики personal / default |
| `GET /metrics` | — | метрики в формате Prometheus |

Примеры (id пользователей и товаров — из артефактов: `personal_recs.csv`, `similar_items.csv`):

```bash
# персональные рекомендации
curl -X POST "http://127.0.0.1:8000/recommendations?user_id=437548958&k=10"
{"recs": [1004870, 1004767, 1004785, 1004873, 1004856, 1004781, 1004835, 1004836, 1004833, 1004957],
 "source": "personal", "online_events": 0, "degraded": false}

# холодный старт: пользователя нет в таблице персональных рекомендаций
curl -X POST "http://127.0.0.1:8000/recommendations?user_id=987654321&k=10"
{"recs": [1004767, 1004856, 4804056, 1005115, 1004739, 1004870, 1002544, 1004741, 1004833, 1002524],
 "source": "default", "online_events": 0, "degraded": false}

# динамический контекст: новое событие меняет выдачу
curl -X POST "http://127.0.0.1:8002/put?user_id=555001&item_id=1002098"
curl -X POST "http://127.0.0.1:8000/recommendations_online?user_id=555001&k=10"
curl -X POST "http://127.0.0.1:8000/recommendations?user_id=555001&k=10"

# мониторинг
curl "http://127.0.0.1:8000/metrics"
```

Краевые случаи:

| Ситуация | Поведение | HTTP |
| :--- | :--- | ---: |
| Пользователь отсутствует в `personal_recs.csv` | топ популярных, `source=default` | 200 |
| Нет онлайн-событий | офлайн-выдача, blending не выполняется | 200 |
| Неизвестный `item_id` | пустые списки похожих | 200 |
| Offline-сервис недоступен | ответ из локального кэша, `degraded=true` | 200 |
| Некорректный тип параметра | `detail` с описанием | 422 |
| Нет обязательного параметра | `detail` с именем параметра | 422 |

## 8. Docker

Образы не требуют PyPI: сервисы работают на стандартной библиотеке (`csv` вместо pandas),
база — `python:3.10-slim`, размер образа 188 МБ.

```bash
cd fastapi_service
docker compose build
docker compose up -d main-app offline-service events-service features-service

docker compose ps              # main-app -> Up (healthy)
curl http://127.0.0.1:8000/healthy
```

Тесты по уже запущенным контейнерам (скрипт не поднимает свои серверы):

```bash
python test_service.py --external
# Ran 7 tests ... OK (skipped=1)
```

Проверка деградации и персистентности истории:

```bash
docker compose stop offline-service
curl -X POST "http://127.0.0.1:8000/recommendations_offline?user_id=<id>&k=10"
# source=default_cache, degraded=true
docker compose start offline-service

curl -X POST "http://127.0.0.1:8002/put?user_id=777001&item_id=1002098"
docker compose restart events-service
curl -X POST "http://127.0.0.1:8002/get?user_id=777001&k=5"   # событие сохранилось
```

Мониторинг:

```bash
docker compose up -d prometheus            # скрапит http://fastapi_app:8000/metrics
docker compose down
```

Если порт 9090 занят: `PROMETHEUS_PORT=9190 docker compose up -d prometheus`.
Путь через FastAPI/uvicorn включается раскомментированием `pip3 install` в Dockerfile
(нужен доступ к PyPI); entrypoint сам выберет uvicorn, если пакеты установлены.

## 9. PostgreSQL (хранилище рекомендаций)

Рекомендации хранятся не только в CSV: те же таблицы загружаются в PostgreSQL, откуда их может
читать сервис, Airflow-DAG или аналитик. S3 в этой версии не используется.

### Схема

| Таблица | Источник (CSV) | Назначение |
| :--- | :--- | :--- |
| `catalog` | `catalog.csv` | каталог: категория, родитель, доступность, цена |
| `default_recs` | `default_recs.csv` | топ популярных (фолбэк холодного старта) |
| `candidates_ranked` | `personal_recs.csv` | персональные рекомендации после ранжирования |
| `online_recs` | `similar_items.csv` | item-to-item для онлайн-выдачи |

DDL и индексы — [`postgres_scripts/schema.sql`](postgres_scripts/schema.sql)
(`PRIMARY KEY` у каталога, `(user_id, rank)` у персональных рекомендаций,
`(itemid_1, score DESC)` у похожих товаров).

### Загрузка

Пароль передаётся только через переменные окружения и в репозиторий не попадает:

```bash
# Linux/macOS
export PGHOST=127.0.0.1 PGPORT=5432 PGUSER=postgres PGPASSWORD=*** PGDATABASE=recsys
python postgres_scripts/load_all.py

# Windows PowerShell
$env:PGPASSWORD="***"; python postgres_scripts/load_all.py --dbname recsys
```

`load_all.py` создаёт базу (если её нет), применяет `schema.sql`, очищает таблицы и загружает
CSV через `\copy`, после чего печатает количество строк. Скрипт идемпотентен: повторный запуск
даёт то же состояние.

### Обратные операции и проверка

```bash
python postgres_scripts/show_table.py  --table-name candidates_ranked --limit 5
python postgres_scripts/load_table.py  --table-name candidates_ranked   # БД -> personal_recs.csv
python postgres_scripts/drop_table.py  --table-name online_recs
```

Сервис по-прежнему читает CSV-артефакты (быстрый старт без БД); выгрузка
`load_table.py` нужна, если таблицы обновил внешний процесс — она кладёт свежие данные в
`fastapi_service/recommendations/`, после чего сервисы перезапускаются.


### Проверено

Загрузка прогнана на PostgreSQL 17.5 (Windows, `psql` 17.5):

| Таблица | Строк | Проверка |
| :--- | ---: | :--- |
| `catalog` | 1 156 | просмотр через `show_table.py` |
| `default_recs` | 100 | топ-10 совпадает с CSV |
| `candidates_ranked` | 121 100 | 1 211 пользователей × 100 рекомендаций |
| `online_recs` | 23 120 | 20 соседей на 1 156 товаров |
| **Итого** | **145 476** | выгрузка `load_table.py` совпала с исходным CSV построчно |

Повторный запуск `load_all.py` даёт те же числа (идемпотентность), `drop_table.py` удаляет
таблицу, `load_table.py` возвращает CSV ровно того формата, который читает сервис.

Соединение настраивается переменными `PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE`; для
совместимости с референсом понимаются и старые имена `DB_DESTINATION_*`. Если `psql` не в
`PATH`, путь задаётся через `PSQL_PATH` (по умолчанию ищется `D:\PostgreSQL\17\bin\psql.exe`).

## 10. Тесты

`fastapi_service/test_service.py` поднимает весь контур в одном процессе, отправляет реальные
HTTP-запросы через `urllib` и пишет журнал в `fastapi_service/test_service.log`.

| # | Сценарий | Проверяет |
| ---: | :--- | :--- |
| 1 | healthcheck | все четыре сервиса отвечают `healthy` |
| 2 | стандартный запрос | 10 уникальных товаров, `source=personal`, совпадение gateway и offline |
| 3 | холодный старт | неизвестный пользователь получает топ популярных |
| 4 | краевые случаи | неизвестный item, нечисловой `k`, отсутствующий `user_id` → 422 |
| 5 | динамический контекст | новое событие меняет онлайн- и смешанную выдачу, сессия исключается |
| 6 | наблюдаемость | счётчики `/stats` и Prometheus-текст `/metrics` |
| 7 | деградация | недоступный offline-сервис → ответ из кэша, `degraded=true` |

Результат: `Ran 7 tests — OK` (≈40 с локально). В режиме `--external` тест деградации
выполняется вручную (остановка контейнера), остальные проходят по контейнерам.

## 11. Структура проекта

```text
.
├── recsys/
│   ├── download_real_data.py        загрузка REES46 (HTTP Range) + конвертация
│   ├── local_data_generator.py      синтетический фолбэк без сети
│   ├── offline_pipeline.py          сквозной офлайн-пайплайн
│   ├── recsys_lib/
│   │   ├── preprocessing.py         очистка, кодирование, temporal split, каталог
│   │   ├── als.py                   implicit ALS на NumPy
│   │   ├── ranker.py                признаки и логистический ранкер
│   │   └── metrics.py               Precision/Recall/NDCG/Coverage@k
│   └── artifacts/metrics.json       метрики и параметры эксперимента
├── fastapi_service/
│   ├── recommendations/             артефакты (CSV, NPZ, JSON)
│   ├── recsys_app/
│   │   ├── core.py                  Recommender, SimilarItems, EventStore
│   │   ├── mini_http.py             маршрутизатор на stdlib
│   │   ├── recommendations_service.py  gateway, blending, fallback
│   │   ├── recs_offline_service.py  офлайн-рекомендации (:8001)
│   │   ├── events_service.py        онлайн-история (:8002)
│   │   ├── features_service.py      похожие товары (:8003)
│   │   ├── service_entrypoint.py    единая точка входа контейнера
│   │   └── fastapi_adapter.py       опциональный адаптер для uvicorn
│   ├── run_local.py                 запуск контура без Docker
│   ├── test_service.py              интеграционные тесты
│   ├── Dockerfile_*                 четыре образа
│   └── docker-compose.yaml          сборка, порты, healthcheck, Prometheus
├── reports/
│   ├── lab9_report.docx             отчёт по работе (≈22 страницы)
│   ├── architecture.png             схема системы
│   ├── make_architecture.py         генератор схемы
│   └── make_report.py               генератор отчёта
├── data/raw/                        локальные CSV в схеме референса
├── postgres_scripts/                хранилище рекомендаций в PostgreSQL
│   ├── pg.py                        клиент на psql (psycopg2 не нужен)
│   ├── schema.sql                   DDL и индексы четырёх таблиц
│   ├── load_all.py                  CSV -> БД, идемпотентная загрузка
│   ├── load_table.py                БД -> CSV для сервиса
│   ├── show_table.py                просмотр таблицы
│   └── drop_table.py                удаление таблицы
├── airflow_service/                 референсные DAG-и (в локальном прогоне не используются)
├── s3_scripts/                      скрипты S3 из референса (не используются: S3 исключён)
└── recsys/recommendation_system.ipynb  исходный ноутбук референса (архив)
```

### Референсные модули

Каталоги `airflow_service/`, `s3_scripts/` и ноутбук `recsys/recommendation_system.ipynb`
относятся к исходному проекту и оставлены как архитектурный референс: они требуют S3-бакет,
MLflow и Docker с доступом к PyPI, поэтому в локальный прогон не входят (S3 в этой версии
исключён, его роль выполняет PostgreSQL). Каталог `postgres_scripts/` — рабочий: именно им
таблицы загружаются в базу и выгружаются обратно. Использование референсных модулей описано
в собственных README
([`airflow_service/README.md`](airflow_service/README.md),
[`fastapi_service/README.md`](fastapi_service/README.md),
[`recsys/README.md`](recsys/README.md)).

## 12. Конфигурация

Переменные окружения (шаблон — [`.env.example`](.env.example)); в локальном запуске
используются значения по умолчанию из `recsys_app/constants.py`.

| Переменная | По умолчанию | Назначение |
| :--- | :--- | :--- |
| `MAIN_APP_PORT` | 8000 | порт gateway |
| `RECS_OFFLINE_SERVICE_PORT` | 8001 | порт офлайн-рекомендаций |
| `EVENTS_SERVICE_PORT` | 8002 | порт сервиса событий |
| `FEATURES_SERVICE_PORT` | 8003 | порт сервиса похожих товаров |
| `MAIN_URL`, `OFFLINE_URL`, `EVENTS_URL`, `FEATURES_URL` | `http://127.0.0.1` | адреса внутренних вызовов (в Docker — имена контейнеров) |
| `RECS_DIR` | `fastapi_service/recommendations` | каталог артефактов |
| `EVENTS_STORE_PATH` | `fastapi_service/events_store.jsonl` | журнал онлайн-истории |
| `INTERNAL_TIMEOUT` | 2.0 | таймаут внутренних вызовов, с |
| `PROMETHEUS_PORT` | 9090 | порт Prometheus в compose |
| `PGHOST`, `PGPORT`, `PGUSER` | `127.0.0.1`, `5432`, `postgres` | подключение к PostgreSQL |
| `PGPASSWORD` | — | пароль (только через окружение, не в репозитории) |
| `PGDATABASE` | `recsys` | база с таблицами рекомендаций |
| `PSQL_PATH` | автопоиск `psql` | путь к клиенту PostgreSQL, если его нет в `PATH` |

## 13. Отличия от референса

Референс рассчитан на S3, PostgreSQL через psycopg2, MLflow-сервер, Docker с PyPI и пакеты `implicit`,
`catboost`, `pyarrow`, `fastapi`, `requests` — в учебной среде это недоступно. Каждый модуль
адаптирован, а не скопирован:

| Проблема референса | Решение |
| :--- | :--- |
| Данные в недоступном S3-бакете | загрузчик реального датасета (HTTP Range) + конвертация в схему референса; синтетический генератор оставлен фолбэком |
| Parquet + pyarrow | CSV для таблиц, NPZ для факторов, JSON для весов ранкера |
| `implicit`, `catboost`, `sklearn` | собственный ALS на NumPy, логистическая регрессия, метрики на NumPy |
| `psycopg2` для работы с PostgreSQL | клиент на `psql` и `\copy`: схема, индексы, идемпотентные загрузка/выгрузка |
| FastAPI/uvicorn/prometheus/requests | HTTP-сервер на stdlib, клиент на `urllib`, свой `/metrics`, FastAPI-адаптер опционален |
| Docker-образы референса | образы без внешних зависимостей, общий entrypoint, healthcheck, volumes |
| Онлайн-история в памяти | JSONL-журнал с восстановлением при старте |
| Падение запроса при недоступности сервиса | fallback на локальный кэш, поле `degraded`, таймаут 2 с |
| Нет валидации параметров | типизация, HTTP 422 с описанием ошибки |

Содержательные доработки: признаки ранкера расширены с 4 до 14 (i2i-близость к истории и к
последнему событию, конверсия, категорийная близость, цена, активность), blending 2:1,
персистентная история, `/stats` и `/metrics`, 7 интеграционных тестов, полная контейнеризация,
хранилище рекомендаций в PostgreSQL вместо S3.

## 14. Ограничения и развитие

**Ограничения текущего прототипа:**

* окно в 3 дня и подвыборка 3000 × 1156 — компромисс под один CPU; абсолютные метрики зависят
  от окна и сезона;
* 45 пользователей holdout остались «холодными» из-за расхождения границ отбора и сплита;
* признак `available` в датасете отсутствует, поэтому его вес нулевой;
* ранкер — логистическая регрессия; CatBoost/LightGBM обычно дают дополнительный прирост;
* ALS хранит плотные матрицы: на каталоге в сотни тысяч товаров нужны разреженные методы и
  approximate nearest neighbours (FAISS/ScaNN).

**Куда развивать:**

1. заменить логистическую регрессию на градиентный бустинг (CatBoost/LightGBM) и сравнить;
2. добавить рекомендации по сессии (`session-based`, GRU4Rec/SASRec) для холодных пользователей;
3. вынести кандидатов в векторный индекс и кэшировать эмбеддинги;
4. добавить A/B-контур: логирование показов и кликов, онлайн-метрики CTR;
5. перевести офлайн-пайплайн в Airflow DAG (в референсе DAG-и уже описаны);
6. расширить мониторинг: latency-гистограммы, алерты на деградацию, drift признаков.

## 15. Артефакты и отчёт

| Файл | Содержимое |
| :--- | :--- |
| [`reports/lab9_report.docx`](reports/lab9_report.docx) | отчёт: данные, архитектура, метрики, логи тестов, Docker, ответы на контрольные вопросы |
| [`reports/architecture.png`](reports/architecture.png) | структурная схема системы |
| [`recsys/artifacts/metrics.json`](recsys/artifacts/metrics.json) | метрики, параметры, важность признаков |
| `fastapi_service/recommendations/` | `default_recs.csv`, `personal_recs.csv`, `similar_items.csv`, `catalog.csv`, `als_factors.npz`, `ranker.json` |
| [`fastapi_service/test_service.log`](fastapi_service/test_service.log) | журнал интеграционных тестов |
| [`reports/lab9_project.zip`](reports/lab9_project.zip) | архив проекта для сдачи |

Отчёт и схема генерируются скриптами (`reports/make_report.py`, `reports/make_architecture.py`)
из актуальных артефактов, поэтому цифры в документе всегда соответствуют последнему прогону.

## Благодарности и лицензия

* датасет: REES46 / Michael Kechinov, «eCommerce behavior data from multi-category store»
  (публичный исследовательский датасет; перед коммерческим использованием проверьте условия
  лицензии на странице Kaggle);
* архитектурный референс: репозиторий `mle-pr-final` (Спринт 3) и материалы курса
  «Архитектура ML-систем»;
* код в этом репозитории — учебный проект, распространяется «как есть» без гарантий.
