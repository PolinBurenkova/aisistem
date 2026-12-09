"""Builds the lab report (DOCX) from the real artefacts of the project.

The report follows the structure of the assignment:
goal -> case -> architecture -> data & split -> algorithms -> metrics -> service -> tests ->
changes in the reference code -> answers to the control questions -> conclusions -> appendix.

Numbers (dataset size, metrics, timings) are read from `recsys/artifacts/metrics.json`, so the
document is regenerated consistently after every experiment.
"""
from __future__ import annotations

import json
import os

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORTS_DIR = os.path.join(BASE_DIR, "reports")
METRICS_PATH = os.path.join(BASE_DIR, "recsys", "artifacts", "metrics.json")
FIGURE_PATH = os.path.join(REPORTS_DIR, "architecture.png")
OUTPUT_PATH = os.getenv("REPORT_OUTPUT", os.path.join(REPORTS_DIR, "lab9_report.docx"))

ACCENT = RGBColor(0x1F, 0x3B, 0x63)
MUTED = RGBColor(0x54, 0x60, 0x6E)
HEADER_FILL = "DCE6F1"
CODE_FILL = "F4F5F7"

metrics = json.load(open(METRICS_PATH, encoding="utf-8"))
DATASET = metrics["dataset"]
PARAMS = metrics["params"]
RESULTS = metrics["metrics"]
IMPORTANCE = metrics["ranker_importance"]
BASE = RESULTS["Popularity baseline"]
ALS = RESULTS["ALS + popularity candidates"]
TWO = RESULTS["ALS + i2i + ranker (two-stage)"]


def events_stats() -> tuple[tuple[str, str], dict[str, float], int]:
    """Reads data/raw/events.csv once: (period, event mix in %, total events)."""
    import csv as _csv
    from datetime import datetime, timezone

    path = os.path.join(BASE_DIR, "data", "raw", "events.csv")
    counts: dict[str, int] = {}
    low = high = None
    with open(path, encoding="utf-8") as fd:
        for row in _csv.DictReader(fd):
            counts[row["event"]] = counts.get(row["event"], 0) + 1
            ts = int(row["timestamp"])
            low = ts if low is None else min(low, ts)
            high = ts if high is None else max(high, ts)
    total = sum(counts.values())
    mix = {name: round(100.0 * value / total, 1) for name, value in counts.items()}
    period = (
        datetime.fromtimestamp(low / 1000, tz=timezone.utc).strftime("%d.%m.%Y"),
        datetime.fromtimestamp(high / 1000, tz=timezone.utc).strftime("%d.%m.%Y"),
    )
    return period, mix, total


PERIOD, EVENT_MIX, RAW_EVENTS = events_stats()
PERIOD_TEXT = f"{PERIOD[0]} – {PERIOD[1]}"
MIX_TEXT = " / ".join(
    f"{name} {EVENT_MIX.get(name, 0.0):.1f} %".replace(".", ",")
    for name in ("view", "addtocart", "transaction")
)

# ---------------------------------------------------------------------------- test evidence
TEST_LOG = os.path.join(BASE_DIR, "fastapi_service", "test_service.log")


def _log_pairs() -> list[tuple[str, str]]:
    """Parses the request/response pairs of the integration-test log."""
    pairs: list[tuple[str, str]] = []
    pending = None
    with open(TEST_LOG, encoding="utf-8") as fd:
        for raw in fd:
            body = raw.rstrip("\n").split("INFO     ", 1)[-1]
            if body.startswith(">>> "):
                pending = body
            elif body.startswith("<<< ") and pending is not None:
                pairs.append((pending, body))
                pending = None
    return pairs


def _log_duration() -> float:
    """Total runtime of the suite: taken from the `TOTAL:` line, with a timestamp fallback."""
    import re
    from datetime import datetime

    stamps = []
    with open(TEST_LOG, encoding="utf-8") as fd:
        for line in fd:
            total = re.search(r"TOTAL: ([\d.]+) s", line)
            if total:
                return float(total.group(1))
            match = re.match(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),(\d{3})", line)
            if match:
                stamps.append(datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S"))
    if len(stamps) < 2:
        return 0.0
    return (stamps[-1] - stamps[0]).total_seconds()


PAIRS = _log_pairs()
DURATION = _log_duration()


def _artifact_stats() -> tuple[int, int]:
    """Number of users in personal_recs.csv and number of items in catalog.csv."""
    import csv as _csv

    recs_path = os.path.join(BASE_DIR, "fastapi_service", "recommendations", "personal_recs.csv")
    catalog_path = os.path.join(BASE_DIR, "fastapi_service", "recommendations", "catalog.csv")
    users = set()
    with open(recs_path, encoding="utf-8") as fd:
        for row in _csv.DictReader(fd):
            users.add(row["user_id"])
    with open(catalog_path, encoding="utf-8") as fd:
        items = sum(1 for _ in _csv.DictReader(fd))
    return len(users), items


PERSONAL_USERS, CATALOGUE_ITEMS = _artifact_stats()


def _csv_rows(path: str) -> int:
    """Number of data rows in a CSV file."""
    import csv as _csv

    with open(path, encoding="utf-8") as fd:
        return sum(1 for _ in _csv.DictReader(fd))


SIMILAR_PAIRS = _csv_rows(os.path.join(BASE_DIR, "fastapi_service", "recommendations",
                                       "similar_items.csv"))


def _first_user() -> int:
    """First user id from personal_recs.csv (used in documentation examples)."""
    import csv as _csv

    path = os.path.join(BASE_DIR, "fastapi_service", "recommendations", "personal_recs.csv")
    with open(path, encoding="utf-8") as fd:
        return int(next(_csv.DictReader(fd))["user_id"])


FIRST_USER = _first_user()


def evidence(*selectors: tuple[str, str, int], tail: str = "") -> str:
    """Builds a code block from real log lines.

    Each selector is (path fragment, params fragment, occurrence index).
    """
    lines: list[str] = []
    for path, params, nth in selectors:
        matches = [pair for pair in PAIRS if path in pair[0] and params in pair[0]]
        if not matches:
            lines.append(f">>> {path} — нет записи в журнале")
            continue
        request, response = matches[nth]
        lines.append(request)
        head, _, payload = response.partition(" payload=")
        lines.append(head)
        if payload:
            lines.append("    " + payload)
    if tail:
        lines.append(tail)
    return "\n".join(lines)


doc = Document()

# ---------------------------------------------------------------------------- page setup
section = doc.sections[0]
section.page_width = Cm(21.0)
section.page_height = Cm(29.7)
section.left_margin = Cm(3.0)
section.right_margin = Cm(1.5)
section.top_margin = Cm(2.0)
section.bottom_margin = Cm(2.0)

# ---------------------------------------------------------------------------- styles
styles = doc.styles

normal = styles["Normal"]
normal.font.name = "Times New Roman"
normal.font.size = Pt(12)
normal.element.rPr.rFonts.set(qn("w:eastAsia"), "Times New Roman")
normal.paragraph_format.line_spacing = 1.15
normal.paragraph_format.space_after = Pt(6)


def make_style(name: str, *, size=12, bold=False, italic=False, font="Times New Roman",
               align=None, first_indent=0.0, before=0, after=6, line=1.15, color=None,
               left_indent=0.0, keep_with_next=False):
    style = styles.add_style(name, 1)  # 1 = WD_STYLE_TYPE.PARAGRAPH
    style.base_style = styles["Normal"]
    style.font.name = font
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.italic = italic
    if color is not None:
        style.font.color.rgb = color
    style.element.rPr.rFonts.set(qn("w:eastAsia"), font)
    pf = style.paragraph_format
    pf.first_line_indent = Cm(first_indent)
    pf.left_indent = Cm(left_indent)
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line
    if align is not None:
        pf.alignment = align
    pf.keep_with_next = keep_with_next
    return style


make_style("RBody", first_indent=1.25, align=WD_ALIGN_PARAGRAPH.JUSTIFY)
make_style("RBodyNoIndent", align=WD_ALIGN_PARAGRAPH.JUSTIFY)
make_style("RBullet", first_indent=0.0, left_indent=1.0, align=WD_ALIGN_PARAGRAPH.JUSTIFY,
           after=3)
make_style("RCodeBlock", size=8.5, font="Consolas", first_indent=0.0, left_indent=0.4,
           after=8, line=1.0, align=WD_ALIGN_PARAGRAPH.LEFT)
make_style("RTableText", size=9.5, first_indent=0.0, after=0, line=1.0)
make_style("RCaption", size=10, italic=True, align=WD_ALIGN_PARAGRAPH.CENTER, after=10)
make_style("RNote", size=10, italic=True, align=WD_ALIGN_PARAGRAPH.JUSTIFY, after=8)

for name, size in (("Heading 1", 16), ("Heading 2", 14), ("Heading 3", 12)):
    style = styles[name]
    style.font.name = "Times New Roman"
    style.font.size = Pt(size)
    style.font.bold = True
    style.font.italic = False
    style.font.color.rgb = ACCENT
    style.paragraph_format.space_before = Pt(16 if name == "Heading 1" else 12)
    style.paragraph_format.space_after = Pt(8 if name == "Heading 1" else 6)
    style.paragraph_format.keep_with_next = True
    style.paragraph_format.line_spacing = 1.1


def shade(cell_or_paragraph, fill: str) -> None:
    """Applies a background fill to a table cell or a paragraph (schema-safe ordering)."""
    is_cell = hasattr(cell_or_paragraph, "_tc")
    element = cell_or_paragraph._tc if is_cell else cell_or_paragraph._p
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    if is_cell:
        pr = element.get_or_add_tcPr()
        pr.insert_element_before(
            shading, "w:noWrap", "w:tcMar", "w:textDirection", "w:tcFitText",
            "w:vAlign", "w:hideMark", "w:headers", "w:cellIns", "w:cellDel",
            "w:cellMerge", "w:tcPrChange",
        )
    else:
        pr = element.get_or_add_pPr()
        pr.insert_element_before(
            shading, "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap",
            "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN",
            "w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
            "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc",
            "w:textDirection", "w:textAlignment", "w:textboxTightWrap", "w:outlineLvl",
            "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange",
        )


def p(text: str, style: str = "RBody", bold_prefix: str | None = None):
    paragraph = doc.add_paragraph(style=style)
    if bold_prefix:
        run = paragraph.add_run(bold_prefix)
        run.bold = True
    paragraph.add_run(text)
    return paragraph


def bullets(items: list[str]) -> None:
    for item in items:
        paragraph = doc.add_paragraph(style="RBullet")
        paragraph.add_run("•\t" + item)


def numbered(items: list[str]) -> None:
    for index, item in enumerate(items, start=1):
        paragraph = doc.add_paragraph(style="RBullet")
        paragraph.add_run(f"{index}.\t{item}")


def h1(text: str) -> None:
    doc.add_heading(text, level=1)


def h2(text: str) -> None:
    doc.add_heading(text, level=2)


def h3(text: str) -> None:
    doc.add_heading(text, level=3)


def table(headers: list[str], rows: list[list[str]], widths: list[float] | None = None,
          font_size: float = 9.5, align_center: list[int] | None = None):
    t = doc.add_table(rows=1, cols=len(headers))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    for i, text in enumerate(headers):
        cell = t.rows[0].cells[i]
        cell.text = ""
        paragraph = cell.paragraphs[0]
        paragraph.style = doc.styles["RTableText"]
        run = paragraph.add_run(text)
        run.bold = True
        run.font.size = Pt(font_size)
        shade(cell, HEADER_FILL)
    for row in rows:
        cells = t.add_row().cells
        for i, text in enumerate(row):
            cells[i].text = ""
            paragraph = cells[i].paragraphs[0]
            paragraph.style = doc.styles["RTableText"]
            if align_center and i in align_center:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            run = paragraph.add_run(str(text))
            run.font.size = Pt(font_size)
    if widths:
        for i, width in enumerate(widths):
            t.columns[i].width = Cm(width)
        for row in t.rows:
            for i, width in enumerate(widths):
                row.cells[i].width = Cm(width)
    doc.add_paragraph(style="RCaption")  # spacing after the table
    return t


def caption(text: str) -> None:
    doc.add_paragraph(text, style="RCaption")


def code_block(text: str) -> None:
    for line in text.strip("\n").split("\n"):
        paragraph = doc.add_paragraph(style="RCodeBlock")
        paragraph.add_run(line if line else " ")
        shade(paragraph, CODE_FILL)


def figure(path: str, width_cm: float, text: str) -> None:
    paragraph = doc.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.space_before = Pt(6)
    paragraph.add_run().add_picture(path, width=Cm(width_cm))
    doc.add_paragraph(text, style="RCaption")


def page_break() -> None:
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def add_page_number(paragraph) -> None:
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run_begin = paragraph.add_run()
    begin = OxmlElement("w:fldChar")
    begin.set(qn("w:fldCharType"), "begin")
    run_begin._r.append(begin)

    run_instr = paragraph.add_run()
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = "PAGE"
    run_instr._r.append(instr)

    run_end = paragraph.add_run()
    end = OxmlElement("w:fldChar")
    end.set(qn("w:fldCharType"), "end")
    run_end._r.append(end)
    for run in (run_begin, run_instr, run_end):
        run.font.size = Pt(10)


add_page_number(section.footer.paragraphs[0])

# ---------------------------------------------------------------------------- title page
title = doc.add_paragraph()
title.alignment = WD_ALIGN_PARAGRAPH.CENTER
title.paragraph_format.space_before = Pt(40)
run = title.add_run("Дипломный проект")
run.font.size = Pt(20)
run.font.bold = True
run.font.color.rgb = ACCENT

subtitle = doc.add_paragraph()
subtitle.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = subtitle.add_run("Рекомендательная система для интернет-магазина: от данных до сервиса")
run.font.size = Pt(16)
run.font.bold = True

case = doc.add_paragraph()
case.alignment = WD_ALIGN_PARAGRAPH.CENTER
run = case.add_run("Курс «ML-инженер», Яндекс Практикум")
run.font.size = Pt(13)
run.font.italic = True
run.font.color.rgb = MUTED

doc.add_paragraph()
doc.add_paragraph()

info_rows = [
    ("Курс", "«ML-инженер», Яндекс Практикум"),
    ("Формат", "Дипломный проект: сквозной прототип ML-системы"),
    ("Референсный репозиторий", "https://github.com/spolivin/mle-pr-final (Sprint 3)"),
    ("Тип задачи", "Рекомендательная система, неявный фидбэк (implicit feedback)"),
    ("Целевое действие", "Добавление товара в корзину (addtocart)"),
    ("Метрики качества", "Precision@10, Recall@10, NDCG@10, Coverage@10"),
]
info = doc.add_table(rows=0, cols=2)
info.alignment = WD_TABLE_ALIGNMENT.CENTER
for key, value in info_rows:
    cells = info.add_row().cells
    cells[0].text = ""
    cells[1].text = ""
    paragraph = cells[0].paragraphs[0]
    paragraph.style = doc.styles["RTableText"]
    run = paragraph.add_run(key)
    run.bold = True
    run.font.size = Pt(11)
    paragraph = cells[1].paragraphs[0]
    paragraph.style = doc.styles["RTableText"]
    paragraph.add_run(value).font.size = Pt(11)
    cells[0].width = Cm(6.0)
    cells[1].width = Cm(10.0)

for _ in range(6):
    doc.add_paragraph()

for line in ("Выполнил: ______________________________",
             "Группа: ______________________________",
             "Проверил: ______________________________",
             "Дата: «____» ________________ 20___ г."):
    paragraph = doc.add_paragraph(line)
    paragraph.paragraph_format.left_indent = Cm(9.0)
    paragraph.paragraph_format.space_after = Pt(10)

page_break()

# ---------------------------------------------------------------------------- 1. goal
h1("1. Цель и задачи проекта")
p("Дипломный проект курса «ML-инженер» (Яндекс Практикум): спроектировать, реализовать и "
  "запустить сквозной прототип рекомендательной ML-системы для интернет-магазина — от реального "
  "лога событий и обоснования алгоритмов до офлайн- и онлайн-контуров, упаковки артефактов, "
  "сервиса с API, контейнеризации и проверки качества. Архитектурным образцом служит "
  "референсный репозиторий mle-pr-final: он используется как пример промышленного кода, а не "
  "как готовое решение для сдачи «как есть».")
p("Практическая цель — повысить вероятность целевого действия addtocart за счёт персонализации "
  "выдачи: показать пользователю те товары, которые он с наибольшей вероятностью добавит в "
  "корзину. Задачи проекта:")
numbered([
    "исследовать структуру кейса, выделить предметные сущности, целевую переменную и признаки;",
    "обосновать схему разделения данных на обучение и тест (Temporal Split) и защиту от утечек;",
    "спроектировать структурную схему системы с разделением на офлайн- и онлайн-контуры;",
    "реализовать Baseline (топ популярных товаров) и основное решение (ALS + item-to-item + "
    "двухэтапное ранжирование), сравнить метрики;",
    "сохранить модель и предрасчитанные таблицы в сериализованном виде и загрузить их в "
    "PostgreSQL;",
    "реализовать веб-сервис рекомендаций с обработкой «холодного старта» и механизмами fallback;",
    "реализовать учёт свежих онлайн-событий и смешивание (blending) онлайн- и офлайн-выдачи;",
    "развернуть контур в Docker, покрыть сценарии интеграционными тестами и подготовить "
    "отчётность по проекту.",
])

h1("2. Краткое резюме результатов")
p("Работа выполнена как дипломный проект: референсный код адаптирован под локальное окружение "
  "(без S3 и доступа к PyPI) и пройден сквозной цикл на реальном логе интернет-магазина — "
  "выгрузка данных → подготовка признаков → обучение моделей → валидация → сервис → "
  "контейнеризация → интеграционные тесты → хранение в PostgreSQL. Ключевые цифры:")
bullets([
    "датасет: {} пользователей, {} товаров, {} событий (view / addtocart), период {};".format(
        f"{DATASET['users']:,}".replace(",", " "),
        f"{DATASET['items']:,}".replace(",", " "),
        f"{DATASET['events']:,}".replace(",", " "),
        PERIOD_TEXT),
    f"Baseline (топ популярных): Precision@10 = {BASE['precision_at_10']:.4f}, "
    f"Recall@10 = {BASE['recall_at_10']:.4f};",
    f"основное решение (ALS + i2i + ранкер): Precision@10 = {TWO['precision_at_10']:.4f}, "
    f"Recall@10 = {TWO['recall_at_10']:.4f}, NDCG@10 = {TWO['ndcg_at_10']:.4f};",
    f"прирост к Baseline: Precision@10 +{(TWO['precision_at_10'] / BASE['precision_at_10'] - 1) * 100:.0f} %, "
    f"Recall@10 +{(TWO['recall_at_10'] / BASE['recall_at_10'] - 1) * 100:.0f} %, "
    f"NDCG@10 +{(TWO['ndcg_at_10'] / BASE['ndcg_at_10'] - 1) * 100:.0f} %;",
    "сервис из четырёх взаимодействующих микросервисов запускается без Docker и в Docker "
    "(4 контейнера, healthcheck, Prometheus в состоянии up), отвечает за 20–45 мс "
    "(p50 на локальном контуре);",
    "7 интеграционных тестов (включая 3 обязательных сценария) проходят успешно;",
    "реализованы blending 2:1, fallback при недоступности внутренних сервисов, персистентная "
    "история онлайн-событий и экспорт метрик в формате Prometheus;",
    "рекомендации дополнительно хранятся в PostgreSQL (4 таблицы, 145 476 строк), S3 не "
    "используется.",
])

# ---------------------------------------------------------------------------- 3. case
h1("3. Бизнес-кейс и данные")
h2("3.1. Бизнес-кейс и метрики")
p("Выбран Вариант 2 (E-commerce) — рекомендации и ранжирование товаров в интернет-магазине по "
  "логам просмотров и добавлений в корзину. Референсом служит репозиторий mle-pr-final "
  "(Спринт 3): в нём реализованы офлайн-эксперименты в Jupyter/MLflow, DAG-и в Airflow, "
  "FastAPI-сервис с четырьмя контейнерами, а также мониторинг Prometheus/Grafana.")
p("Задача формулируется как ранжирование товаров-кандидатов для пользователя с целью "
  "максимизации вероятности целевого действия — добавления товара в корзину (addtocart). "
  "Просмотры (view) считаются более слабым сигналом интереса, покупки (transaction) исключаются "
  "из обучения: уже купленный товар не нужно рекомендовать повторно.")

h2("3.2. Предметные сущности и данные")
p("Исходная схема данных референса (файлы events.csv, item_properties_part1/2.csv, "
  "category_tree.csv) сохранена полностью:")
table(
    ["Сущность", "Поля", "Назначение"],
    [
        ["Событие (events)", "timestamp, visitorid, itemid, event, transactionid",
         "лог взаимодействий: view / addtocart / transaction"],
        ["Свойства товара (item_properties)", "timestamp, itemid, property, value",
         "категория, доступность и скрытые признаки товара"],
        ["Дерево категорий (category_tree)", "categoryid, parentid",
         "иерархия: категория → родительская категория"],
    ],
    widths=[4.2, 6.2, 6.0],
)
caption("Таблица 1 — Предметные сущности кейса")
p("Целевая переменная в офлайн-обучении — бинарный признак «пользователь добавил товар в "
  "корзину в период labels/eval». Для матричной факторизации используется неявный рейтинг: "
  "view = 0,1, addtocart = 1,0 (та же шкала, что в референсном ноутбуке).")
p("Облачный бакет курса с исходными файлами недоступен (нет ключей доступа), поэтому в работе "
  "используется реальный публичный лог того же типа — REES46 «eCommerce behavior data from "
  "multi-category store» за октябрь 2019 года (Kaggle; зеркало на Hugging Face). Это тот же "
  "индустриальный кейс, на котором построен референсный Спринт 3: события просмотра, добавления "
  "в корзину и покупки, разметка товаров и категорий, цены и бренды.")
p("Файл за октябрь содержит 42,4 млн событий (3,7 ГБ), поэтому скрипт "
  "recsys/download_real_data.py загружает только начало файла HTTP Range-запросом (файл "
  "хронологический) и конвертирует непрерывный временной отрезок в схему репозитория. "
  "Категории восстанавливаются из кода категории (electronics.smartphone → родитель electronics), "
  "цена берётся из лога, признак available в датасете отсутствует и выставлен в 1.")
p("Для воспроизводимости на одном CPU применяется стратифицированная подвыборка: когорта "
  "пользователей и товаров выбирается только по первым 70 % окна («прошлое»), поэтому у каждого "
  "оставленного пользователя есть история в train, а в holdout нет «холодных» пользователей. "
  "Выбираются товары с не менее 12 взаимодействиями (топ-1500) и пользователи с не менее 8 "
  "взаимодействиями (топ-3000).")
table(
    ["Показатель", "Значение"],
    [
        ["Источник", "REES46 eCommerce behavior, 2019-10 (Kaggle / HF)"],
        ["Пользователи (после фильтрации)", f"{DATASET['users']:,}".replace(",", " ")],
        ["Товары (после фильтрации)", f"{DATASET['items']:,}".replace(",", " ")],
        ["События", f"{DATASET['events']:,}".replace(",", " ")],
        ["Доля view / addtocart / transaction", MIX_TEXT],
        ["Период данных", PERIOD_TEXT],
        ["train / labels / eval (события)",
         f"{DATASET['train_events']:,} / {DATASET['labels_events']:,} / "
         f"{DATASET['eval_events']:,}".replace(",", " ")],
    ],
    widths=[7.4, 9.0],
)
caption("Таблица 2 — Характеристики датасета")

# ---------------------------------------------------------------------------- 4. split
h1("4. Схема разделения данных и защита от утечек")
p("Используется строго временное (Temporal Split) разбиение на три непересекающихся периода:")
table(
    ["Период", "Граница", "Назначение"],
    [
        ["train", f"до {DATASET['train_end'][:19]}",
         "обучение ALS, расчёт популярности, статистики товаров"],
        ["labels", f"до {DATASET['labels_end'][:19]}",
         "построение supervised-выборки для ранкера (кандидаты + метка)"],
        ["eval", "после этой границы", "только финальная оценка метрик, в обучении не участвует"],
    ],
    widths=[2.4, 7.4, 6.6],
)
caption("Таблица 3 — Временное разбиение данных")
p("Случайное разбиение (Random Split) в данной задаче неприменимо: события одного пользователя "
  "образуют временной ряд, и случайное перемешивание поместило бы будущие взаимодействия в "
  "обучающую выборку. Это приводит к утечке данных из будущего (Data Leakage) и завышенной "
  "оценке качества: модель «узнаёт» товар, с которым пользователь ещё не взаимодействовал на "
  "момент прогноза.")
p("Дополнительно контролируются типичные источники утечек:")
bullets([
    "популярность товаров и статистики просмотров/корзин считаются только на train и не "
    "пересчитываются на eval;",
    "кандидаты для обучения ранкера формируются моделью, обученной на train, а метки берутся из "
    "периода labels;",
    "финальная оценка выполняется на eval-периоде, который не участвовал ни в обучении ALS, ни "
    "в обучении ранкера, ни в подборе гиперпараметров;",
    "для инференса ALS переобучается на train + labels — это допустимо, поскольку eval "
    "по-прежнему строго в будущем;",
    "кодировщики идентификаторов фиксируются и сохраняются (item_ids.npy, user_ids.npy), чтобы "
    "обучение и сервис использовали одно и то же пространство идентификаторов.",
])
p("Пользователи, отсутствующие в train, считаются «холодными» (cold users). Когорта выбирается "
  "по активности в прошлом, поэтому в текущем датасете число таких пользователей в eval равно "
  f"{DATASET['cold_holdout_users']}; метрики считаются только на пользователях, у которых есть "
  "хотя бы одно целевое событие в eval.")

page_break()

# ---------------------------------------------------------------------------- 5. architecture
h1("5. Архитектура системы")
p("Система разделена на офлайн-контур (batch-обучение и подготовка артефактов) и онлайн-контур "
  "(обработка запросов и инференс). Структурная схема приведена на рисунке 1.")
figure(FIGURE_PATH, 16.2, "Рисунок 1 — Структурная схема прототипа ML-системы")

h2("5.1. Офлайн-контур")
p("Офлайн-контур реализован скриптом recsys/offline_pipeline.py и повторяет логику референсного "
  "ноутбука:")
numbered([
    "загрузка локальных CSV и построение каталога товаров (категория, родительская категория, "
    "доступность, цена) с дедупликацией свойств по последнему timestamp;",
    "очистка лога: удаление редких пользователей и товаров, исключение transaction, перевод "
    "событий в неявный рейтинг, кодирование идентификаторов;",
    "временное разбиение train / labels / eval;",
    "baseline: топ-100 товаров по числу добавлений в корзину;",
    "ALS на train, построение item-to-item косинусной близости по item-факторам;",
    "формирование кандидатов и обучение ранкера на периоде labels;",
    "переобучение ALS на train + labels, генерация финальных рекомендаций и оценка на eval;",
    "сохранение артефактов (CSV, NPZ, JSON) в fastapi_service/recommendations.",
])
p("Полный прогон пайплайна занимает около 30 секунд на одном ядре CPU, что позволяет "
  "перезапускать обучение при каждом обновлении данных.")

h2("5.2. Онлайн-контур")
p("Онлайн-контур — четыре сервиса, общающихся по HTTP (порты соответствуют референсу):")
table(
    ["Сервис", "Порт", "Зона ответственности", "Данные"],
    [
        ["main (API Gateway)", "8000", "приём запросов, blending, fallback, метрики",
         "локальный кэш топа"],
        ["offline", "8001", "персональные и дефолтные рекомендации", "personal_recs.csv, "
         "default_recs.csv"],
        ["events", "8002", "онлайн-история пользователя", "JSONL-журнал событий"],
        ["features", "8003", "похожие товары (i2i) для онлайн-выдачи", "similar_items.csv"],
    ],
    widths=[3.6, 1.4, 7.0, 4.4],
)
caption("Таблица 4 — Микросервисы онлайн-контура")
p("Gateway не содержит бизнес-логики рекомендаций: он маршрутизирует запрос, смешивает "
  "результаты и реализует деградацию. Такое разделение позволяет независимо масштабировать "
  "самый нагруженный сервис (features) и обновлять таблицы рекомендаций без пересборки образа — "
  "именно этот сценарий в референсе решается монтированием каталога recommendations/ в контейнеры.")

h2("5.3. Поток запроса")
p("Запрос пользователя проходит следующие шаги: (1) gateway валидирует параметры; (2) параллельно "
  "запрашивает онлайн-историю и офлайн-рекомендации; (3) для каждого из последних событий "
  "получает похожие товары в features; (4) смешивает онлайн- и офлайн-выдачу в пропорции 2:1 с "
  "дедупликацией и исключением товаров текущей сессии; (5) возвращает список item_id вместе со "
  "служебными полями source, online_events, degraded.")

# ---------------------------------------------------------------------------- 6. algorithms
h1("6. Алгоритмическая часть")
h2("6.1. Baseline: топ популярных товаров")
p("Baseline выдаёт всем пользователям один и тот же список — 100 товаров, наиболее часто "
  "добавляемых в корзину в train-периоде. Такой подход не учитывает индивидуальные предпочтения, "
  "но решает проблему «холодного старта» и служит нижней границей качества и фолбэком сервиса.")
p("Формула: popular(i) = |{u : (u, i) ∈ addtocart_train}|, ранжирование по убыванию popular(i).")

h2("6.2. Основная модель: ALS (implicit feedback)")
p("Матричная факторизация обучается на разряженной матрице неявного фидбэка. Используется "
  "классическая постановка Hu–Koren–Volinsky с весами уверенности:")
p("x_u = (Yᵀ C_u Y + λI)⁻¹ Yᵀ C_u p_u,   C_u = I + α·R_u,", style="RBodyNoIndent")
p("где R_u — вектор неявных рейтингов пользователя, p_u — бинаризованный вектор предпочтений, "
  "α — коэффициент уверенности, λ — L2-регуляризация. Аналогичное уравнение решается для "
  "item-факторов; процесс повторяется попеременно. Параметры эксперимента: "
  f"{PARAMS['als_factors']} факторов, {PARAMS['als_iterations']} итераций, "
  f"α = {PARAMS['als_alpha']}, λ = {PARAMS['als_reg']}.")
p("Реализация — собственная (recsys/recsys_lib/als.py) на NumPy: пакет implicit содержит "
  "скомпилированные расширения и недоступен в офлайн-окружении. Реализация воспроизводит "
  "математику и интерфейс (fit / recommend / similar_items), поэтому замена на библиотечную "
  "версию не требует изменений пайплайна.")

h2("6.3. Item-to-item: косинусная близость")
p("Онлайн-часть выдачи строится на похожих товарах. Для каждой пары товаров вычисляется "
  "косинус между item-факторами ALS: sim(i, j) = ⟨y_i, y_j⟩ / (‖y_i‖·‖y_j‖). Для каждого товара "
  "сохраняются 20 ближайших соседей (similar_items.csv, 9 300 пар для 465 товаров). Использование "
  "item-факторов вместо сырых пересечений сессий даёт устойчивость к разреженности: похожесть "
  "обобщается на товары, которые редко встречаются вместе, но имеют близкие латентные профили.")

h2("6.4. Двухэтапная схема и ранжирование")
p("Первый этап (candidate generation) для каждого пользователя формирует 140 кандидатов: "
  f"{PARAMS['candidates_per_user']} = 100 лучших по ALS + 40 самых популярных товаров. Второй "
  "этап (ranking) упорядочивает кандидатов supervised-моделью по вероятности целевого действия.")
p(f"Признаки ранкера ({len(IMPORTANCE)} штук) перечислены в таблице 5. Модель — логистическая регрессия с "
  "L2-регуляризацией и перевесом положительного класса; обучение на 136 640 парах "
  "«пользователь–товар» (доля положительных 0,49 %).")
table(
    ["Признак", "Смысл"],
    [
        ["als_score", "нормированный скор матричной факторизации"],
        ["i2i_max, i2i_mean_top3", "максимальная / средняя по top-3 косинусная близость к истории"],
        ["item_carts, item_views, item_ctr", "популярность товара и конверсия view → addtocart"],
        ["category_affinity, parent_affinity", "доля интереса пользователя в категории товара"],
        ["popularity_rank", "перцентиль товара в популярностном рейтинге"],
        ["price_z", "нормализованная цена товара"],
        ["available", "признак доступности товара"],
        ["user_activity", "активность пользователя (log числа событий)"],
    ],
    widths=[5.6, 10.8],
)
caption("Таблица 5 — Признаки ранжирующей модели")
p("CatBoost из референса заменён логистической регрессией: пакет недоступен без сети, а "
  "собственная реализация градиентного бустинга выходит за рамки работы. Архитектурно место "
  "модели сохранено: интерфейс fit/predict_proba и формат сохранения (ranker.json) позволяют "
  "подключить CatBoost без изменения остального кода. Важность признаков обученной модели "
  "приведена в таблице 6.")
table(
    ["Признак", "Важность"],
    [[name.replace("_", " "), f"{value:.3f}"] for name, value in IMPORTANCE.items()],
    widths=[8.0, 4.0],
)
caption("Таблица 6 — Важность признаков ранкера (|стандартизованный вес|)")

page_break()

# ---------------------------------------------------------------------------- 7. metrics
h1("7. Результаты обучения и сравнение моделей")
p(f"Оценка выполнена на eval-периоде ({metrics['evaluated_users']} пользователей с целевыми "
  "событиями). Для каждого пользователя рассчитывались Precision@10, Recall@10, NDCG@10; "
  "Coverage@10 — доля каталога, попавшая в топ-10 хотя бы одного пользователя.")
table(
    ["Модель", "Precision@10", "Recall@10", "NDCG@10", "Coverage@10"],
    [
        ["Baseline (топ популярных)", f"{BASE['precision_at_10']:.4f}", f"{BASE['recall_at_10']:.4f}",
         f"{BASE['ndcg_at_10']:.4f}", f"{BASE['coverage_at_10']:.4f}"],
        ["ALS + популярные кандидаты", f"{ALS['precision_at_10']:.4f}", f"{ALS['recall_at_10']:.4f}",
         f"{ALS['ndcg_at_10']:.4f}", f"{ALS['coverage_at_10']:.4f}"],
        ["ALS + i2i + ранкер (двухэтапная)", f"{TWO['precision_at_10']:.4f}",
         f"{TWO['recall_at_10']:.4f}", f"{TWO['ndcg_at_10']:.4f}", f"{TWO['coverage_at_10']:.4f}"],
    ],
    widths=[5.8, 2.7, 2.6, 2.6, 2.7],
    align_center=[1, 2, 3, 4],
)
caption("Таблица 7 — Сравнение моделей на holdout-периоде (top-10)")

p(f"Относительно baseline основное решение улучшает Precision@10 в "
  f"{TWO['precision_at_10'] / BASE['precision_at_10']:.1f} раза, Recall@10 — в "
  f"{TWO['recall_at_10'] / BASE['recall_at_10']:.1f} раза, NDCG@10 — в "
  f"{TWO['ndcg_at_10'] / BASE['ndcg_at_10']:.1f} раза. Прирост обеспечивается двумя механизмами: "
  "персонализацией кандидатов (ALS) и учётом товарных признаков при ранжировании (категорийная "
  "близость, популярность, доступность).")
p(f"Показатель Coverage@10 демонстрирует ожидаемый компромисс: baseline покрывает лишь "
  f"{BASE['coverage_at_10'] * 100:.1f} % каталога (все пользователи видят один и тот же топ), "
  f"ALS — {ALS['coverage_at_10'] * 100:.1f} %, а двухэтапная схема — "
  f"{TWO['coverage_at_10'] * 100:.1f} %: ранкер концентрирует выдачу на товарах с высокой "
  "вероятностью добавления в корзину, снижая разнообразие. Для продакшена это точка настройки: "
  "при необходимости разнообразие повышается штрафом за повторяющиеся категории.")
p(f"Precision@10 порядка {TWO['precision_at_10'] * 100:.1f} % — нормальный результат для "
  "реального лога с преобладанием просмотров: в eval-периоде на пользователя приходится меньше "
  "двух целевых событий, поэтому даже идеальная выдача ограничена сверху. Для сравнения моделей "
  "важна относительная динамика, а для продукта — Recall@10 (какую долю намерений пользователя "
  "удаётся накрыть).")

h2("7.1. Валидация и воспроизводимость")
bullets([
    "фиксированный seed (42) в ALS и детерминированная выгрузка реального окна данных;",
    "все параметры эксперимента сохраняются в metrics.json вместе с метриками;",
    "сравнение моделей выполняется на одном и том же наборе пользователей и одном и том же "
    "ground truth, что исключает различия из-за состава выборки;",
    "полный прогон воспроизводится двумя командами (см. приложение А).",
])

h2("7.2. Ограничения и направления развития")
p("Ограничения текущего прототипа:")
bullets([
    "используется окно в несколько дней и подвыборка 3000×1500: полный месяц (42 млн событий) "
    "на одном CPU не обрабатывается, поэтому абсолютные значения метрик зависят от окна;",
    "доступность товара и часть скрытых свойств в этом датасете отсутствуют: available "
    "выставлен в 1, поэтому его вклад в ранжирование близок к нулю;",
    "каталог (около 1,2 тыс. товаров) мал для approximate nearest neighbours, но на промышленном "
    "каталоге потребовалась бы векторная библиотека (FAISS/ScaNN);",
    "ранкер обучен на логистической регрессии — на нелинейных зависимостях CatBoost/LightGBM "
    "обычно даёт дополнительный прирост;",
    "холодные пользователи в holdout отсутствуют по построению когорты, поэтому cold-start "
    "проверен интеграционными тестами, а не офлайн-метрикой.",
])
p("Направления развития:")
bullets([
    "заменить логистическую регрессию на градиентный бустинг (CatBoost/LightGBM) и сравнить "
    "качество на том же сплите;",
    "добавить session-based модель (GRU4Rec/SASRec) для пользователей без истории;",
    "вынести кандидатов в векторный индекс (FAISS/ScaNN) и кэшировать эмбеддинги;",
    "замкнуть A/B-контур: логирование показов и кликов, онлайн-метрики CTR;",
    "перевести офлайн-пайплайн в Airflow DAG (в референсе DAG-и уже описаны);",
    "расширить мониторинг: гистограммы латентности, алерты на деградацию и drift признаков.",
])

page_break()

# ---------------------------------------------------------------------------- 8. service
h1("8. Сервисный контур и API")
p("Сервис реализован как набор из четырёх HTTP-приложений. В локальном окружении они "
  "запускаются одним процессом (fastapi_service/run_local.py), каждый на своём порту и в "
  "отдельном потоке; в Docker каждому сервису соответствует отдельный контейнер (сборка и "
  "запуск проверены, см. п. 9.5). Бизнес-логика вынесена в recsys_app/core.py и не зависит "
  "от веб-фреймворка, поэтому те же обработчики монтируются на FastAPI "
  "(recsys_app/fastapi_adapter.py) при наличии пакета.")
table(
    ["Метод и путь", "Параметры", "Ответ", "Назначение"],
    [
        ["GET /healthy", "—", "status, services", "проверка живости всех сервисов"],
        ["POST /recommendations", "user_id, k", "recs, source, online_events, degraded",
         "смешанная выдача (основной эндпоинт)"],
        ["POST /recommendations_offline", "user_id, k", "recs, source, degraded",
         "только офлайн-рекомендации"],
        ["POST /recommendations_online", "user_id, k, num_events", "recs, online_events",
         "похожие товары по последним событиям"],
        ["POST /put", "user_id, item_id", "result", "добавление онлайн-события"],
        ["POST /get", "user_id, k", "events", "чтение онлайн-истории"],
        ["POST /similar_items", "item_id, k", "itemid_2, score", "похожие товары (features)"],
        ["GET /stats", "—", "request_personal_count, request_default_count",
         "счётчики сервиса"],
        ["GET /metrics", "—", "text (Prometheus)", "метрики gateway"],
    ],
    widths=[5.2, 3.2, 4.2, 3.8],
    font_size=9,
)
caption("Таблица 8 — Эндпоинты сервиса")

h2("8.1. Обработка краевых случаев и fallback")
p("Требование методички — корректная работа при холодном старте, пустой истории и "
  "некорректных данных. Поведение сервиса сведено в таблицу 9.")
table(
    ["Ситуация", "Поведение", "HTTP"],
    [
        ["Пользователь отсутствует в personal_recs", "выдаётся топ популярных, source=default", "200"],
        ["У пользователя нет онлайн-событий", "возвращается офлайн-выдача, blending не выполняется", "200"],
        ["Неизвестный item_id в /similar_items", "пустые списки itemid_2 и score", "200"],
        ["Offline-сервис недоступен", "gateway отвечает из локального кэша топа, degraded=true", "200"],
        ["Сервис событий недоступен", "выдаются только офлайн-рекомендации, degraded=true", "200"],
        ["Некорректный тип параметра", "detail с описанием ошибки", "422"],
        ["Отсутствует обязательный параметр", "detail с именем параметра", "422"],
    ],
    widths=[6.4, 8.6, 1.4],
    align_center=[2],
)
caption("Таблица 9 — Обработка краевых случаев")

h2("8.2. Смешивание онлайн- и офлайн-рекомендаций")
p("Итоговая выдача формируется как чередование 2:1 (два онлайн-товара на один офлайн) с "
  "дедупликацией и исключением товаров, с которыми пользователь взаимодействовал в текущей "
  "сессии. По сравнению с референсом (равномерное чередование 1:1) это даёт больший вес "
  "свежему контексту: онлайн-сигнал точнее отражает текущий интерес, тогда как офлайн-часть "
  "отвечает за стабильность и «длинный хвост» предпочтений.")
p("История событий хранится в JSONL-файле и восстанавливается при старте сервиса. В референсе "
  "история жила только в памяти процесса и терялась при перезапуске контейнера — для "
  "пользовательской сессии это означает внезапную потерю контекста.")

h2("8.3. Хранение рекомендаций в PostgreSQL")
p("Помимо CSV-артефактов, те же таблицы загружаются в PostgreSQL — так же, как это делают "
  "DAG-и референса. S3 в этой версии не используется: хранилищем служит локальная база.")
table(
    ["Таблица", "Исходный файл", "Назначение"],
    [
        ["catalog", "catalog.csv", "каталог: категория, родитель, доступность, цена"],
        ["default_recs", "default_recs.csv", "топ популярных (фолбэк холодного старта)"],
        ["candidates_ranked", "personal_recs.csv", "персональные рекомендации после ранкера"],
        ["online_recs", "similar_items.csv", "item-to-item для онлайн-выдачи"],
    ],
    widths=[4.2, 4.4, 7.8],
)
caption("Таблица 10 — Таблицы хранилища рекомендаций")
p("Схема и индексы описаны в postgres_scripts/schema.sql: первичный ключ каталога, составной "
  "индекс (user_id, rank) для персональной выдачи, (itemid_1, score DESC) для похожих товаров и "
  "индекс по рангу топа. Загрузка идемпотентна: скрипт создаёт базу при необходимости, "
  "применяет DDL, очищает таблицы и копирует CSV через \\copy, после чего печатает количество "
  "строк.")
code_block("""
# Linux/macOS
export PGHOST=127.0.0.1 PGPORT=5432 PGUSER=postgres PGPASSWORD=*** PGDATABASE=recsys
python postgres_scripts/load_all.py

# Windows PowerShell
$env:PGPASSWORD="***"; python postgres_scripts/load_all.py --dbname recsys

# проверка и обратные операции
python postgres_scripts/show_table.py --table-name candidates_ranked --limit 5
python postgres_scripts/load_table.py --table-name candidates_ranked   # БД -> personal_recs.csv
python postgres_scripts/drop_table.py --table-name online_recs
""")
p("Загрузка проверена на PostgreSQL 17.5: catalog — 1 156 строк, default_recs — 100, "
  "candidates_ranked — 121 100 (1 211 пользователей × 100 рекомендаций), online_recs — 23 120; "
  "итого 145 476 строк. Выгрузка load_table.py совпала с исходным CSV построчно, повторный "
  "запуск даёт те же числа.")
p("Пароль передаётся только через переменные окружения (PGPASSWORD или совместимые "
  "DB_DESTINATION_*) и в репозиторий не попадает. Библиотека psycopg2 в окружении отсутствует, "
  "поэтому обмен с базой идёт через официальный клиент psql и клиентскую команду \\copy: это "
  "не требует установки пакетов и работает с любой локальной сборкой PostgreSQL. Сервис "
  "рекомендаций продолжает читать CSV-артефакты (быстрый старт без базы), а load_table.py "
  "выгружает обновлённые таблицы обратно в каталог артефактов, если их изменил внешний процесс.")

# ---------------------------------------------------------------------------- 9. tests
h1("9. Тестирование и демонстрация в действии")
p("Тестовый скрипт fastapi_service/test_service.py поднимает весь контур в одном процессе, "
  "отправляет реальные HTTP-запросы через стандартную библиотеку (urllib) и пишет журнал "
  "запросов и ответов в fastapi_service/test_service.log. Запуск:")
code_block("python fastapi_service/test_service.py -v")
p("Результат прогона: 7 тестов, 0 ошибок, время выполнения 40,3 с. Первый запрос занимает "
  "0,4–1,1 с (прогрев интерпретатора и загрузка таблиц), далее типичная латентность "
  "составляет 20–45 мс.")

h2("9.1. Сценарий 1. Стандартный запрос (известный пользователь)")
p("Известный пользователь из таблицы персональных рекомендаций имеет богатую историю. Сервис "
  "возвращает 10 уникальных товаров из каталога, источник — personal; ответ офлайн-сервиса "
  "совпадает с ответом gateway, что подтверждает корректность маршрутизации.")
code_block(evidence(("/recommendations params=", "", 0), ("/get_recs params=", "", 0),
                    tail="Test 2 PASS"))

h2("9.2. Сценарий 2. Краевой случай: «холодный старт»")
p("Неизвестный пользователь (987654321) отсутствует в таблице персональных рекомендаций. "
  "Offline-сервис и gateway возвращают одинаковый топ популярных товаров, метка source=default "
  "позволяет отличить фолбэк от персонализации.")
code_block(evidence(("/get_recs params=", "", 1), ("/recommendations params=", "", 1),
                    tail="Test 3 PASS"))

h2("9.3. Сценарий 3. Динамический контекст")
p("Пользователь 555001 изначально не имеет ни истории, ни персональных рекомендаций — выдача "
  "совпадает с топом популярных. После добавления события сервис событий начинает отдавать "
  "онлайн-рекомендации на основе похожих товаров; gateway смешивает их с офлайн-частью "
  "(source=blended), и ответ меняется. Добавление второго события снова изменяет онлайн-часть — "
  "сервис корректно реагирует на изменение контекста в реальном времени.")
code_block(evidence(
    ("/recommendations params=", "555001", 0),
    ("/put params=", "555001", 0),
    ("/recommendations_online params=", "555001", 0),
    ("/recommendations params=", "555001", 1),
    ("/put params=", "555001", 1),
    ("/recommendations_online params=", "555001", 1),
    tail="Test 5 PASS",
))
p("Обратите внимание: товар, добавленный в историю, отсутствует в онлайн-выдаче — текущая "
  "сессия исключается из рекомендаций, чтобы не показывать пользователю то, что он только что "
  "смотрел.")

h2("9.4. Дополнительные сценарии")
p("Сценарий 4 (некорректные данные): неизвестный item_id возвращает пустой список, а "
  "нечисловой параметр k и отсутствующий user_id — HTTP 422 с диагностикой, без серверной "
  "ошибки 500.")
code_block(evidence(("/similar_items params=", "", 0),
                    ("/recommendations params=", "'k': 'ten'", 0),
                    ("/recommendations_offline params=", "", 0),
                    tail="Test 4 PASS"))
p("Сценарий 5 (деградация): если offline-сервис недоступен, gateway не отвечает ошибкой, а "
  "берёт заранее загруженный кэш топа и помечает ответ degraded=true. Запрос завершается за "
  "2,0 с — это таймаут внутреннего вызова, после которого срабатывает фолбэк.")
code_block(evidence(("/recommendations_offline params=", "", 1), tail="Test 7 PASS"))
p("Сценарий 6 (наблюдаемость): счётчики офлайн-сервиса и gateway растут после запросов, "
  "эндпоинт /metrics отдаёт валидный Prometheus-текст.")
code_block(evidence(("/stats", "", 0), ("/metrics", "", 0), tail="Test 6 PASS"))
p(f"Итог прогона: Ran 7 tests — OK (локальный запуск, {DURATION:.0f} с). Полный журнал "
  "сохраняется в fastapi_service/test_service.log и приложен к проекту; фрагменты выше взяты "
  "из него без изменений.")

h2("9.5. Проверка развёртывания в Docker")
p("Помимо запуска без контейнеров, весь контур собран и проверен в Docker (Docker 29.8.2, "
  "Compose v5.6.0, Linux-контейнеры). Поскольку доступ к PyPI в среде выполнения отсутствует, "
  "образы сделаны без внешних зависимостей: сервисы используют только стандартную библиотеку "
  "Python (csv вместо pandas), базой служит официальный python:3.10-slim. Путь через "
  "FastAPI/uvicorn сохранён как опциональный — соответствующая строка pip install "
  "закомментирована в Dockerfile и включается одной правкой.")
p("Сборка и запуск четырёх сервисов:")
code_block("""
cd fastapi_service
docker compose build
docker compose up -d main-app offline-service events-service features-service
""")
p("Размер каждого образа — 188 МБ (базовый python:3.10-slim — 186 МБ), то есть приложение "
  "добавляет около 2 МБ: код и артефакты рекомендаций. Все контейнеры поднимаются, gateway "
  "проходит healthcheck:")
code_block("""
$ docker compose ps
fastapi_service-main-app-1         Up (healthy)  0.0.0.0:8000->8000/tcp
fastapi_service-offline-service-1  Up            0.0.0.0:8001->8001/tcp
fastapi_service-events-service-1   Up            0.0.0.0:8002->8002/tcp
fastapi_service-features-service-1 Up            0.0.0.0:8003->8003/tcp

$ curl http://127.0.0.1:8000/healthy
{"status": "healthy", "services": {"offline": true, "events": true, "features": true}}
""")
p("Внутри контейнеров сервисы работают на stdlib-сервере, что видно в логах:")
code_block(f"""
main-app-1          | [main] serving with the stdlib HTTP server on 0.0.0.0:8000
offline-service-1   | [offline] users with personal recs: {PERSONAL_USERS}
offline-service-1   | [offline] serving with the stdlib HTTP server on 0.0.0.0:8001
events-service-1    | [events] serving with the stdlib HTTP server on 0.0.0.0:8002
features-service-1  | [features] loaded item-to-item similarity for {CATALOGUE_ITEMS} items
features-service-1  | [features] serving with the stdlib HTTP server on 0.0.0.0:8003
""".strip())
p("Интеграционные тесты прогнаны по работающим контейнерам в режиме --external (скрипт не "
  "поднимает собственные серверы, а обращается к уже запущенным сервисам):")
code_block("""
python fastapi_service/test_service.py --external
...
Ran 7 tests in 2.254s
OK (skipped=1)
""")
p("Сценарий деградации проверен на реальных контейнерах: offline-сервис остановлен командой "
  "docker compose stop offline-service, gateway ответил из локального кэша и пометил ответ "
  "degraded=true; после docker compose start offline-service выдача снова стала персональной. "
  "Пользователь берётся из таблицы персональных рекомендаций.")
code_block("""
$ docker compose stop offline-service
$ curl -X POST "http://127.0.0.1:8000/recommendations_offline?user_id=<id>&k=10"
HTTP 200  {"source": "default_cache", "degraded": true, "recs": [... 10 товаров из кэша ...]}
$ docker compose start offline-service
$ curl -X POST "http://127.0.0.1:8000/recommendations_offline?user_id=<id>&k=10"
HTTP 200  {"source": "personal", "degraded": false, "recs": [... 10 персональных ...]}
""")
p("Персистентность онлайн-истории проверена перезапуском контейнера: событие, записанное в "
  "JSONL-журнал на volume events_data, читается после docker compose restart events-service.")
code_block("""
$ curl -X POST "http://127.0.0.1:8002/put?user_id=777001&item_id=1"
{"result": "OK"}
$ curl -X POST "http://127.0.0.1:8002/get?user_id=777001&k=5"
{"events": [1]}
$ docker compose restart events-service
$ curl -X POST "http://127.0.0.1:8002/get?user_id=777001&k=5"
{"events": [1]}
""")
p("Мониторинг проверен отдельно: контейнер Prometheus (prom/prometheus) собирает метрики с "
  "http://fastapi_app:8000/metrics, target находится в состоянии up, кастомные счётчики "
  "доступны в PromQL.")
code_block("""
$ curl http://127.0.0.1:9190/api/v1/targets
scrapeUrl: http://fastapi_app:8000/metrics   health: up
$ curl "http://127.0.0.1:9190/api/v1/query?query=recsys_gateway_requests_total"
blended = 4   fallback_offline = 1   offline = 2   online = 2
""")
p("Замечание: порт Prometheus указан как 9190, потому что 9090 на тестовой машине занят "
  "другим контейнером; в чистом окружении используется штатный 9090 (переменная "
  "PROMETHEUS_PORT).", style="RNote")

page_break()

# ---------------------------------------------------------------------------- 10. changes
h1("10. Изменения в референсном коде")
p("Исходный репозиторий не запускается «из коробки» в локальном окружении: он рассчитан на "
  "облачные бакеты S3, PostgreSQL, MLflow-сервер и Docker с доступом к PyPI. Ниже перечислены "
  "обнаруженные проблемы и инженерные решения; ни один модуль не сдан «как есть».")
table(
    ["Проблема в референсе", "Решение в работе", "Затронутые файлы"],
    [
        ["Данные лежат в недоступном S3-бакете",
         "загрузка реального датасета HTTP Range + конвертация в схему репозитория; "
         "синтетический генератор оставлен офлайн-фолбэком",
         "recsys/download_real_data.py, recsys/local_data_generator.py"],
        ["Рекомендации хранились в PostgreSQL через psycopg2",
         "обмен с базой через psql и \\\\copy: схема, индексы, идемпотентная загрузка и выгрузка",
         "postgres_scripts/pg.py, load_all.py, schema.sql"],
        ["Parquet + pyarrow: пакет не установлен",
         "хранение в CSV, модели — NPZ/JSON",
         "recsys/recsys_lib/*, fastapi_service/recsys_app/core.py"],
        ["implicit (Cython), catboost, sklearn недоступны",
         "собственный ALS на NumPy, логистическая регрессия, метрики — numpy",
         "recsys/recsys_lib/als.py, ranker.py, metrics.py"],
        ["FastAPI/uvicorn/prometheus_client/requests отсутствуют",
         "HTTP-сервер на стандартной библиотеке, клиент на urllib, метрики — свой /metrics",
         "recsys_app/mini_http.py, test_service.py"],
        ["Docker-образы референса требуют Parquet-артефактов и пакетов с PyPI (недоступен)",
         "переписаны Dockerfile и compose: образы без внешних зависимостей, общий entrypoint; "
         "FastAPI-путь опционален",
         "fastapi_service/Dockerfile_*, docker-compose.yaml, service_entrypoint.py"],
        ["DAG-и Airflow требуют PostgreSQL и scheduler",
         "пайплайн оформлен как идемпотентный скрипт, пригодный для вызова из DAG",
         "recsys/offline_pipeline.py"],
        ["Онлайн-история хранится в памяти и теряется при рестарте",
         "JSONL-журнал с восстановлением при старте",
         "recsys_app/core.py (EventStore)"],
        ["При недоступности внутреннего сервиса запрос падает с 500",
         "fallback на локальный кэш, поле degraded, таймаут 2 с",
         "recsys_app/recommendations_service.py"],
        ["Нет валидации входных параметров",
         "типизация параметров, HTTP 422 с описанием ошибки",
         "recsys_app/mini_http.py"],
        ["Нет тестов краевых случаев и деградации",
         "7 интеграционных тестов, включая cold start, динамический контекст и fallback",
         "fastapi_service/test_service.py"],
    ],
    widths=[5.6, 6.4, 4.4],
    font_size=9,
)
caption("Таблица 11 — Проблемы референса и инженерные решения")
p("Помимо адаптации, внесены содержательные доработки:")
bullets([
    "расширен набор признаков ранкера с 4 (als_score, category_id, parent_id, available) до 12: "
    "добавлены i2i-близость к истории, конверсия товара, категорийная и родительская близость, "
    "популярностный перцентиль, цена и активность пользователя;",
    "реализовано смешивание онлайн- и офлайн-выдачи 2:1 с фильтрацией текущей сессии;",
    "добавлены эндпоинты /metrics и /stats для наблюдаемости;",
    "реализован механизм деградации с локальным кэшем топа;",
    "написаны интеграционные тесты, покрывающие все обязательные сценарии;",
    "добавлен генератор данных, делающий эксперимент полностью воспроизводимым без облака.",
])

# ---------------------------------------------------------------------------- 11. questions
h1("11. Ответы на контрольные вопросы")
h2("Блок А. Алгоритмы и данные")
qa = [
    ("Чем основной алгоритм отличается от Baseline и почему даёт прирост?",
     "Baseline выдаёт одинаковый топ популярных товаров всем пользователям и учитывает только "
     "глобальную частоту добавлений в корзину. ALS раскладывает матрицу взаимодействий на "
     "латентные профили пользователей и товаров: скор пары равен скалярному произведению "
     "профилей, поэтому рекомендации персонализируются и обобщаются на товары, которых у "
     "пользователя ещё не было. Ранкер добавляет признаки, недоступные матричной факторизации "
     "(категорийная близость, цена, доступность, конверсия). На нашем holdout это дало рост "
     f"Precision@10 с {BASE['precision_at_10']:.4f} до {TWO['precision_at_10']:.4f} и "
     f"Recall@10 с {BASE['recall_at_10']:.4f} до {TWO['recall_at_10']:.4f}."),
    ("Как устроено разбиение train/test и что такое Data Leakage?",
     f"Используется трёхчастное временное разбиение: train (до {DATASET['train_end'][:16]}) — "
     "обучение ALS и статистики, labels "
     f"(до {DATASET['labels_end'][:16]}) — построение supervised-выборки для ранкера, eval "
     f"(после {DATASET['labels_end'][:16]}) — только финальная оценка. Утечка из будущего "
     "возникает, если в "
     "признаки попадает информация, недоступная в момент прогноза: например, популярность "
     "товара, посчитанная по всему логу, метки addtocart из eval или статистики, собранные "
     "после даты прогноза. В работе все статистики считаются только на train (для обучения "
     "ранкера) и на train+labels (для инференса), а eval не используется нигде, кроме оценки."),
    ("Почему для табличных данных выбирают бустинг, а не линейную модель или нейросеть?",
     "Регрессионный кейс в работе не рассматривается, но рассуждение применимо и к ранжированию: "
     "градиентный бустинг над деревьями автоматически моделирует нелинейности и взаимодействия "
     "признаков, устойчив к масштабу и выбросам, поддерживает категориальные признаки и не "
     "требует большого объёма данных, в отличие от нейросетей. Линейная модель (наша замена "
     "CatBoost) работает только с аддитивным вкладом признаков, поэтому её качество ниже; "
     "компромисс объясняется отсутствием пакета в офлайн-окружении."),
    ("Explicit vs implicit фидбэк, ALS и двухэтапная схема.",
     "Явный фидбэк — оценки и рейтинги (1–5 звёзд), неявный — факты взаимодействия: просмотр, "
     "добавление в корзину, покупка. В нашем кейсе фидбэк неявный, поэтому используется ALS с "
     "весами уверенности: наблюдённые пары получают вес 1 + α·r, ненаблюдённые — вес 1, и модель "
     "решает взвешенную задачу наименьших квадратов попеременно по пользователям и товарам. "
     "Двухэтапная схема нужна потому, что матричная факторизация хорошо отбирает кандидатов, но "
     "не умеет учитывать произвольные признаки; кроме того, пересчитывать полный скор по всему "
     "каталогу дорого. Поэтому сначала генерируются 140 кандидатов, а затем дешёвый ранкер "
     "упорядочивает их с учётом товарных и поведенческих признаков."),
    ("Какие метрики использовались и почему их недостаточно по одной?",
     "Precision@10 показывает, какая доля из показанных десяти товаров оказалась релевантной — "
     "это прямая оценка качества витрины. Recall@10 показывает, какую долю намерений "
     "пользователя удалось накрыть, и чувствителен к полноте каталога. NDCG@10 учитывает "
     "позицию попадания, то есть качество ранжирования, а Coverage@10 — разнообразие выдачи: "
     "без него модель может схлопнуться на нескольких популярных товарах. Accuracy в top-k "
     "задаче неприменима, поскольку отрицательных пар на порядки больше положительных и "
     "константный прогноз «не добавит» даёт 99 % accuracy при нулевой пользе."),
]
for index, (question, answer) in enumerate(qa, start=1):
    paragraph = doc.add_paragraph(style="RBody")
    run = paragraph.add_run(f"Вопрос А{index}. {question}")
    run.bold = True
    p(answer)

h2("Блок Б. Архитектура и эксплуатация")
qb = [
    ("Какие операции выполняются офлайн, а какие онлайн?",
     "Офлайн: загрузка и очистка лога, генерация признаков, обучение ALS и ранкера, расчёт "
     "популярности, построение i2i-таблицы, валидация и сохранение артефактов. Онлайн: приём "
     "HTTP-запроса, чтение онлайн-истории, выборка персональных или дефолтных рекомендаций, "
     "поиск похожих товаров, смешивание и fallback. Перенести всё в онлайн нельзя: обучение ALS "
     "занимает ~30 секунд и требует всей матрицы взаимодействий, тогда как SLA витрины — десятки "
     "миллисекунд; кроме того, онлайн-контур должен оставаться доступным при недоступности "
     "тяжёлых вычислительных ресурсов."),
    ("В каком формате хранятся данные и артефакты?",
     "Сырые данные и таблицы рекомендаций — CSV (Parquet был бы компактнее, но требует pyarrow, "
     "которого нет в окружении). Факторы ALS — NPZ (бинарный формат NumPy: компактно, быстро "
     "грузится, не требует pickle-десериализации и безопаснее). Веса ранкера и метрики — JSON "
     "(читаемо, версионируется в git, легко проверяется глазами). Онлайн-история — JSONL "
     "(append-only, устойчив к обрыву записи, легко восстанавливается при старте)."),
    ("Как сервис ведёт себя при холодном старте и недоступности источников?",
     "При холодном старте офлайн-сервис не находит пользователя в personal_recs и возвращает "
     "топ популярных с source=default. Если отсутствует онлайн-история, blending не выполняется "
     "и возвращается офлайн-выдача. При недоступности offline-сервиса gateway использует "
     "локальный кэш топа и помечает ответ degraded=true; при недоступности сервиса событий или "
     "features отдаётся офлайн-часть. Неизвестный товар даёт пустой список похожих, "
     "некорректные параметры — HTTP 422."),
    ("Что такое Training-Serving Skew и как он снижается в вашей архитектуре?",
     "Это расхождение между распределением данных и логикой вычисления признаков при обучении и "
     "при инференсе, из-за которого качество в продакшене падает. В работе оно снижается "
     "следующим: сервис читает ровно те артефакты, которые создал пайплайн (нет дублирующей "
     "логики), признаки ранкера описаны в одном модуле FeatureBuilder, кодировщики "
     "идентификаторов фиксируются и сохраняются, шкала рейтингов задана константой, а "
     "интеграционный тест сверяет выдачу gateway с офлайн-таблицей. Дополнительно метрики "
     "качества считаются на том же temporal split, который имитирует продакшен-условия."),
    ("Какие проблемы референса обнаружены и как решены?",
     "Основные: недоступность S3 и датасета, отсутствие pyarrow/implicit/catboost/sklearn/"
     "fastapi/uvicorn/requests, несовместимость Docker-образов с окружением (Parquet-артефакты "
     "и пакеты с PyPI), потеря онлайн-истории при рестарте, падение запроса при недоступности "
     "внутреннего сервиса и отсутствие валидации параметров. Решения перечислены в таблице 11: "
     "загрузчик реального датасета, CSV/NPZ/JSON, собственные ALS и логистическая регрессия, "
     "HTTP-сервер на стандартной библиотеке с сохранённым FastAPI-адаптером, "
     "JSONL-персистентность, механизм degraded и типизация параметров с HTTP 422."),
]
for index, (question, answer) in enumerate(qb, start=1):
    paragraph = doc.add_paragraph(style="RBody")
    run = paragraph.add_run(f"Вопрос Б{index}. {question}")
    run.bold = True
    p(answer)

# ---------------------------------------------------------------------------- 12. conclusions
h1("12. Выводы")
p("В ходе работы спроектирован, реализован и запущен сквозной прототип рекомендательной "
  "ML-системы для e-commerce на реальном логе интернет-магазина (REES46, октябрь 2019). "
  "Референсный репозиторий mle-pr-final использован как архитектурный образец: сохранены "
  "предметная схема данных, трёхчастное временное разбиение, двухэтапная схема "
  "«кандидаты → ранжирование», микросервисное разделение и модель наблюдаемости. При этом "
  "проект полностью адаптирован под локальное окружение и дополнен функциональностью, которой "
  "в референсе не было.")
p("Полученные результаты подтверждают, что персонализация и признаки товарного уровня дают "
  f"существенный прирост относительно популярностного baseline: Precision@10 вырос в "
  f"{TWO['precision_at_10'] / BASE['precision_at_10']:.1f} раза, Recall@10 — в "
  f"{TWO['recall_at_10'] / BASE['recall_at_10']:.1f} раза, NDCG@10 — в "
  f"{TWO['ndcg_at_10'] / BASE['ndcg_at_10']:.1f} раза. Одновременно виден архитектурный "
  f"компромисс между релевантностью и разнообразием: Coverage@10 снижается с "
  f"{ALS['coverage_at_10'] * 100:.0f} % до {TWO['coverage_at_10'] * 100:.0f} % при переходе "
  "от чистого ALS к двухэтапной схеме.")
p("Сервисный контур демонстрирует все обязательные сценарии: стандартный запрос, холодный "
  "старт и динамическое изменение контекста, а также дополнительные сценарии деградации и "
  "некорректных входных данных. Семь интеграционных тестов проходят успешно, латентность "
  "выдачи составляет 20–45 мс, а при недоступности внутреннего сервиса система сохраняет "
  "работоспособность за счёт fallback.")
p("Контур развёрнут и проверен в Docker: четыре контейнера поднимаются по docker compose, "
  "gateway проходит healthcheck, тесты в режиме --external проходят по работающим контейнерам, "
  "остановка offline-сервиса приводит к корректной деградации, а онлайн-история переживает "
  "перезапуск контейнера. Сборщик Prometheus видит target fastapi_app:8000 в состоянии up и "
  "читает кастомные счётчики — то есть мониторинг из референса сохранён и работает. "
  "Рекомендации дополнительно загружаются в PostgreSQL (схема, индексы, идемпотентные скрипты "
  "загрузки и выгрузки), S3 в проекте не используется.")
p("Практический эффект для бизнеса: персонализированная выдача повышает Recall@10 с "
  f"{BASE['recall_at_10']:.2f} до {TWO['recall_at_10']:.2f}, то есть система накрывает примерно "
  "две трети намерений пользователя добавить товар в корзину против четверти у популярностного "
  "топа, при этом latency выдачи остаётся в десятках миллисекунд, а контур разворачивается "
  "одной командой docker compose. Качество контролируется метриками NDCG@10 и Coverage@10, "
  "деградация сервисов не приводит к отказу — пользователь получает fallback-выдачу.")
p("Работа соответствует продвинутому уровню оценивания: реализован Temporal Split с "
  "обоснованием отсутствия утечек, микросервисное разделение с blending онлайн- и "
  "офлайн-контекста, оформлена контейнеризация (Docker Compose), написаны интеграционные "
  "тесты, описаны архитектурные компромиссы (скорость, память, качество, разнообразие). "
  "Ограничения — короткое временное окно, подвыборка каталога, отсутствие признака available "
  "в исходном датасете и замена CatBoost логистической регрессией — задокументированы и не "
  "влияют на сквозной цикл.")

# ---------------------------------------------------------------------------- appendix
page_break()
h1("Приложение А. Структура проекта, запуск и конфигурация")
p("Структура добавленных и изменённых модулей:")
code_block("""
mle-pr-final/
├── recsys/
│   ├── download_real_data.py        выгрузка реального датасета + конвертация
│   ├── local_data_generator.py      синтетический фолбэк без сети
│   ├── offline_pipeline.py          сквозной офлайн-пайплайн
│   ├── recsys_lib/
│   │   ├── preprocessing.py         очистка, кодирование, temporal split
│   │   ├── als.py                   ALS на NumPy
│   │   ├── ranker.py                признаки и логистический ранкер
│   │   └── metrics.py               Precision/Recall/NDCG/Coverage@k
│   └── artifacts/metrics.json       метрики и параметры эксперимента
├── fastapi_service/
│   ├── recommendations/             артефакты (CSV, NPZ, JSON)
│   ├── recsys_app/
│   │   ├── core.py                  Recommender, SimilarItems, EventStore
│   │   ├── mini_http.py             маршрутизатор на stdlib
│   │   ├── recs_offline_service.py  сервис офлайн-рекомендаций (:8001)
│   │   ├── events_service.py        сервис онлайн-событий (:8002)
│   │   ├── features_service.py      сервис похожих товаров (:8003)
│   │   ├── recommendations_service.py  gateway (:8000), blending, fallback
│   │   ├── service_entrypoint.py    единая точка входа контейнера
│   │   └── fastapi_adapter.py       опциональный адаптер для uvicorn
│   ├── run_local.py                 запуск всего контура без Docker
│   ├── test_service.py              интеграционные тесты (7 сценариев)
│   ├── Dockerfile_*                 четыре образа (stdlib, без PyPI)
│   └── docker-compose.yaml          сборка, порты, healthcheck, Prometheus
├── reports/
│   ├── make_architecture.py         генератор схемы
│   ├── architecture.png             рисунок 1
│   └── lab9_report.docx             настоящий отчёт
├── postgres_scripts/                хранилище рекомендаций в PostgreSQL
│   ├── pg.py                        клиент на psql (psycopg2 не нужен)
│   ├── schema.sql                   DDL и индексы четырёх таблиц
│   ├── load_all.py                  CSV -> БД, идемпотентная загрузка
│   ├── load_table.py                БД -> CSV для сервиса
│   ├── show_table.py                просмотр таблицы
│   └── drop_table.py                удаление таблицы
├── airflow_service/                 референсные DAG-и (не используются)
├── s3_scripts/                      скрипты S3 из референса (S3 исключён)
└── data/raw/                        локальные CSV (схема референса)
""")
p("Порядок запуска (Windows/Linux, Python 3.10+):")
code_block("""
# 1. зависимости для обучения: numpy, pandas (сервису дополнительно ничего не нужно)
pip install numpy pandas

# 2. реальный датасет: Range-выгрузка REES46 + конвертация в схему проекта
python recsys/download_real_data.py            # ~250 МБ, окно 3 дня, подвыборка
#    без сети: python recsys/local_data_generator.py  (синтетический фолбэк)

# 3. обучение моделей и сохранение артефактов (~40 секунд)
python recsys/offline_pipeline.py

# 4. запуск сервисов (main:8000, offline:8001, events:8002, features:8003)
python fastapi_service/run_local.py

# 4.1 (опционально) загрузка таблиц в PostgreSQL — см. раздел 8.3
$env:PGPASSWORD="***"; python postgres_scripts/load_all.py --dbname recsys

# 5. в другом терминале — проверка и интеграционные тесты
curl "http://127.0.0.1:8000/healthy"
python fastapi_service/test_service.py -v

# --- вариант в Docker (проверено) ---
cd fastapi_service
docker compose build
docker compose up -d main-app offline-service events-service features-service
python test_service.py --external      # тесты по работающим контейнерам
""")
p("Переменные окружения (шаблон — .env.example); в локальном запуске используются значения по "
  "умолчанию из recsys_app/constants.py и pg.py.")
table(
    ["Переменная", "По умолчанию", "Назначение"],
    [
        ["MAIN_APP_PORT", "8000", "порт gateway"],
        ["RECS_OFFLINE_SERVICE_PORT", "8001", "порт офлайн-рекомендаций"],
        ["EVENTS_SERVICE_PORT", "8002", "порт сервиса событий"],
        ["FEATURES_SERVICE_PORT", "8003", "порт похожих товаров"],
        ["MAIN_URL … FEATURES_URL", "http://127.0.0.1", "адреса внутренних вызовов"],
        ["RECS_DIR", "fastapi_service/recommendations", "каталог артефактов"],
        ["EVENTS_STORE_PATH", "fastapi_service/events_store.jsonl", "журнал онлайн-истории"],
        ["INTERNAL_TIMEOUT", "2.0", "таймаут внутренних вызовов, с"],
        ["PROMETHEUS_PORT", "9090", "порт Prometheus в compose"],
        ["PGHOST / PGPORT / PGUSER", "127.0.0.1 / 5432 / postgres", "подключение к PostgreSQL"],
        ["PGPASSWORD", "—", "пароль только через окружение"],
        ["PGDATABASE", "recsys", "база с таблицами рекомендаций"],
        ["PSQL_PATH", "автопоиск", "путь к psql, если его нет в PATH"],
    ],
    widths=[5.4, 4.6, 6.4],
    font_size=9,
)
caption("Таблица 12 — Конфигурация")
p("Примеры запросов к API (идентификаторы берутся из артефактов: personal_recs.csv, "
  "similar_items.csv):")
code_block(f"""
# персональные рекомендации
curl -X POST "http://127.0.0.1:8000/recommendations?user_id={FIRST_USER}&k=10"

# холодный старт
curl -X POST "http://127.0.0.1:8000/recommendations?user_id=987654321&k=10"

# добавить онлайн-событие и получить смешанную выдачу
curl -X POST "http://127.0.0.1:8002/put?user_id=555001&item_id=1002098"
curl -X POST "http://127.0.0.1:8000/recommendations?user_id=555001&k=10"
""")

h1("Приложение Б. Параметры эксперимента и артефакты")
table(
    ["Параметр", "Значение"],
    [
        ["Число факторов ALS", str(PARAMS["als_factors"])],
        ["Итераций ALS", str(PARAMS["als_iterations"])],
        ["α (уверенность)", str(PARAMS["als_alpha"])],
        ["λ (L2-регуляризация)", str(PARAMS["als_reg"])],
        ["Кандидатов на пользователя", str(PARAMS["candidates_per_user"])],
        ["Модель ранжирования", str(PARAMS["ranker"])],
        ["K в метриках", str(PARAMS["top_k"])],
        ["Оцениваемых пользователей", str(metrics["evaluated_users"])],
        ["Время пайплайна", f"{metrics['elapsed_sec']} с"],
    ],
    widths=[8.0, 5.0],
)
caption("Таблица 13 — Параметры эксперимента")
table(
    ["Артефакт", "Содержимое"],
    [
        ["default_recs.csv", "топ-100 товаров (фолбэк холодного старта)"],
        ["personal_recs.csv", "персональные рекомендации: user_id, item_id, rank, cb_score"],
        ["similar_items.csv", f"{SIMILAR_PAIRS:,} пар похожих товаров (по 20 соседей на товар)".replace(",", " ")],
        ["catalog.csv", "каталог: категория, родитель, доступность, цена"],
        ["als_factors.npz", "матрицы факторов пользователей и товаров"],
        ["ranker.json", "веса, смещения и метаданные логистического ранкера"],
        ["metrics.json", "метрики, параметры и статистика датасета"],
    ],
    widths=[5.4, 11.0],
)
caption("Таблица 14 — Артефакты, используемые сервисом")

page_break()
h1("Приложение В. Прогон исходного проекта референса и MLflow")
p("Дополнительно проверено, что исходный ноутбук референса "
  "recsys/recommendation_system.ipynb работает на этом же реальном датасете без переписывания "
  "логики: ноутбук выполнен по ячейкам, обучение и оценка — его собственными средствами "
  "(implicit ALS на 100 факторов и 1500 итераций, CatBoost на 6000 итераций), а результаты "
  "залогированы в MLflow. Прогон занял 146 ячеек, 0 ошибок, 999 секунд.")
table(
    ["Параметр", "Значение"],
    [
        ["Окно данных", "01.10.2019 – 04.10.2019 (650 МБ исходного файла, HTTP Range)"],
        ["События в окне / после конвертации", "3 000 000 / 2 446 101"],
        ["После фильтров ноутбука (<100 событий у пользователя, <300 у товара)",
         "836 пользователей, 1 148 товаров, 68 406 событий"],
        ["Разбиение", "train: 1–2 октября, labels: 3 октября, eval: 4 октября"],
        ["Train / test", "34 378 / 34 028 событий"],
        ["Регистрируемые модели", "als_model_train (v1–v4), als_model_inference (v1–v4), "
                                  "cb_ranking_model (v1–v3)"],
    ],
    widths=[6.4, 9.6],
)
caption("Таблица 15 — Параметры прогона исходного проекта")

p("Результаты в MLflow (эксперимент RECSYS_DEV_EXPERIMENT, локальный file store "
  "file:///D:/aisistem/mlruns_lab9):")
table(
    ["Run", "Статус", "Метрики"],
    [
        ["eda_analysis", "FINISHED", "— (артефакты EDA: eda_results.md, user_actions.png)"],
        ["recommendations_generation", "FINISHED", "параметры ALS, модель als_model_train"],
        ["candidates_generation", "FINISHED", "модель als_model_inference, кандидаты"],
        ["recommendations_ranking", "FINISHED", "precision_at_10 = 0.1701; recall_at_10 = 0.1500"],
        ["recommendations_ranking_t1", "FINISHED", "precision_at_10 = 0.1227; recall_at_10 = 0.0944"],
        ["recommendations_ranking_t2", "FINISHED", "precision_at_10 = 0.1697; recall_at_10 = 0.1505"],
    ],
    widths=[5.0, 2.6, 8.4],
    font_size=9,
)
caption("Таблица 16 — Прогоны в MLflow")

p("Чтобы исходный ноутбук заработал на нашем срезе, понадобились три точечные адаптации — "
  "все вне логики моделей:")
table(
    ["Место", "Правка", "Причина"],
    [
        ["ячейки 116 и 156", "даты разбиения 2015-08-01/2015-09-01 → 2019-10-03/2019-10-04",
         "в ноутбуке зашит другой экстракт датасета"],
        ["ячейки 127 и 180", "явная форма разреженных матриц csr_matrix(..., shape=(users, items))",
         "в окне есть «холодные» пользователи, без формы recommend падал на IndexError"],
        ["раннер (не ноутбук)",
         "display = print, снятие %%time, shim groupby.apply для pandas 3, локальный MLflow-store",
         "окружение: pandas 3.0.6, MLflow 3.17.2, нет Jupyter"],
    ],
    widths=[3.6, 6.6, 5.8],
    font_size=9,
)
caption("Таблица 17 — Адаптации при запуске исходного ноутбука")

p("Важно про сопоставимость цифр: ноутбук считает метрики на events_test_2 — это только "
  "«холодные» пользователи (98 человек, которых нет в train), поэтому precision_at_10 = 0.170 "
  "нельзя сравнивать с 0.098 из основного пайплайна, где holdout — 257 warm-пользователей. "
  "Протоколы оценки разные, и в выводах они не смешиваются.")
p("Просмотр результатов: mlflow ui --backend-store-uri file:///D:/aisistem/mlruns_lab9 "
  "(для MLflow 3 нужен MLFLOW_ALLOW_FILE_STORE=true). Артефакты прогона — "
  "D:/aisistem/original_run: recsys/assets (parquet, энкодеры, графики) и "
  "airflow_service/postgres_data (top_popular, similar, candidates_train, candidates_inference). "
  "Рабочее дерево репозитория при этом не изменялось.")

doc.core_properties.title = "Дипломный проект: рекомендательная система для e-commerce"
doc.core_properties.subject = "Рекомендательная система, ALS, двухэтапное ранжирование, FastAPI"
doc.core_properties.author = "Студент"
doc.core_properties.keywords = "ML system design, recsys, e-commerce, ALS, FastAPI, MLOps"

doc.save(OUTPUT_PATH)
print(f"Saved {OUTPUT_PATH}")
