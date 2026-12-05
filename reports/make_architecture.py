"""Renders the architecture diagram of the prototype (reports/architecture.png).

The diagram is generated programmatically so that it stays reproducible and can be re-rendered
after any change of the pipeline.  Pillow is used because matplotlib is not available in the
offline environment.
"""
from __future__ import annotations

import os

from PIL import Image, ImageDraw, ImageFont

W, H = 1800, 1180
BG = "#FFFFFF"
INK = "#1F2A37"
MUTED = "#54606E"

FONT_DIR = "C:/Windows/Fonts"
TITLE = ImageFont.truetype(os.path.join(FONT_DIR, "arialbd.ttf"), 34)
SUB = ImageFont.truetype(os.path.join(FONT_DIR, "arial.ttf"), 22)
PANEL = ImageFont.truetype(os.path.join(FONT_DIR, "arialbd.ttf"), 22)
BOXT = ImageFont.truetype(os.path.join(FONT_DIR, "arialbd.ttf"), 19)
BOXB = ImageFont.truetype(os.path.join(FONT_DIR, "arial.ttf"), 16)

OFF_FILL, OFF_BORDER = "#EAF2FB", "#5B8FC9"
ON_FILL, ON_BORDER = "#EAF7EF", "#4E9B6B"
ST_FILL, ST_BORDER = "#FDF3E3", "#C99441"
NOTE_FILL, NOTE_BORDER = "#F4F1FB", "#8B7BBE"


def box(draw, x, y, w, h, title, lines, fill, border, title_font=BOXT, body_font=BOXB):
    draw.rounded_rectangle([x, y, x + w, y + h], radius=12, fill=fill, outline=border, width=2)
    draw.text((x + 16, y + 12), title, font=title_font, fill=INK)
    offset = y + 12 + title_font.size + 6
    for line in lines:
        draw.text((x + 16, offset), line, font=body_font, fill=MUTED)
        offset += body_font.size + 4


def arrow(draw, points, color="#3C4A5A", width=3, dashed=False):
    """Draws an orthogonal polyline arrow through the given points."""
    if dashed:
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            length = max(abs(x2 - x1), abs(y2 - y1))
            steps = max(int(length // 12), 1)
            for i in range(steps):
                if i % 2:
                    continue
                sx = x1 + (x2 - x1) * i / steps
                sy = y1 + (y2 - y1) * i / steps
                ex = x1 + (x2 - x1) * (i + 1) / steps
                ey = y1 + (y2 - y1) * (i + 1) / steps
                draw.line([sx, sy, ex, ey], fill=color, width=width)
    else:
        draw.line(points, fill=color, width=width, joint="curve")

    (x1, y1), (x2, y2) = points[-2], points[-1]
    size = 11
    if x1 == x2:
        direction = 1 if y2 > y1 else -1
        draw.polygon([(x2, y2), (x2 - size, y2 - direction * size * 1.6),
                      (x2 + size, y2 - direction * size * 1.6)], fill=color)
    else:
        direction = 1 if x2 > x1 else -1
        draw.polygon([(x2, y2), (x2 - direction * size * 1.6, y2 - size),
                      (x2 - direction * size * 1.6, y2 + size)], fill=color)


def build() -> Image.Image:
    image = Image.new("RGB", (W, H), BG)
    draw = ImageDraw.Draw(image)

    draw.text((40, 24), "Архитектура прототипа рекомендательной ML-системы", font=TITLE, fill=INK)
    draw.text((40, 70), "Вариант 2 (E-commerce): офлайн-обучение, сервисный контур и мониторинг",
              font=SUB, fill=MUTED)

    # ---------------------------------------------------------------- offline panel
    draw.rounded_rectangle([30, 120, 880, 800], radius=16, outline=OFF_BORDER, width=3, fill="#F7FAFE")
    draw.text((52, 136), "OFFLINE-КОНТУР  (batch, переобучение по расписанию / Airflow)",
              font=PANEL, fill="#2F5F9A")

    box(draw, 60, 182, 360, 96, "1. Источник данных",
        ["• REES46 eCommerce behavior (Oct 2019),",
         "  реальный лог view/cart/purchase",
         "• download_real_data.py: HTTP Range → data/raw"],
        OFF_FILL, OFF_BORDER)

    box(draw, 470, 182, 380, 96, "2. Подготовка данных",
        ["• фильтрация редких user/item",
         "• rating: view=0.1, addtocart=1.0, transaction — out",
         "• Temporal split: train / labels / eval"],
        OFF_FILL, OFF_BORDER)

    box(draw, 60, 330, 360, 110, "3. Генерация кандидатов",
        ["• Baseline: топ-100 популярных товаров",
         "• ALS (implicit feedback, 24 фактора)",
         "• i2i: косинус между item-факторами",
         "• 100 ALS + 40 популярных на пользователя"],
        OFF_FILL, OFF_BORDER)

    box(draw, 470, 330, 380, 110, "4. Ранжирование (двухэтапная схема)",
        ["• 12 признаков: als_score, i2i, популярность,",
         "  category affinity, цена, доступность",
         "• LogisticRegression (NumPy) вместо CatBoost",
         "• обучение на периоде labels"],
        OFF_FILL, OFF_BORDER)

    box(draw, 60, 490, 360, 100, "5. Валидация на holdout",
        ["• Precision@10, Recall@10",
         "• NDCG@10, Coverage@10",
         "• 607 пользователей с положительными",
         "  событиями в eval-периоде"],
        OFF_FILL, OFF_BORDER)

    box(draw, 470, 490, 380, 100, "6. Артефакты",
        ["• default_recs.csv, personal_recs.csv",
         "• similar_items.csv, catalog.csv",
         "• als_factors.npz, ranker.json"],
        OFF_FILL, OFF_BORDER)

    arrow(draw, [(420, 230), (468, 230)])
    arrow(draw, [(240, 278), (240, 328)])
    arrow(draw, [(660, 278), (660, 328)])
    arrow(draw, [(240, 440), (240, 488)])
    arrow(draw, [(660, 440), (660, 488)])
    arrow(draw, [(420, 385), (468, 385)])

    # ---------------------------------------------------------------- online panel
    draw.rounded_rectangle([920, 120, 1770, 800], radius=16, outline=ON_BORDER, width=3, fill="#F8FCF9")
    draw.text((942, 136), "ONLINE-КОНТУР  (inference в реальном времени)",
              font=PANEL, fill="#2E7A4E")

    box(draw, 950, 182, 290, 84, "Клиент / витрина",
        ["HTTP-запрос: user_id, k",
         "ответ: список item_id + source"],
        ON_FILL, ON_BORDER)

    box(draw, 1300, 176, 440, 96, "API Gateway — main:8000",
        ["/recommendations  ·  /recommendations_offline",
         "/recommendations_online  ·  /healthy  ·  /metrics",
         "таймаут внутренних вызовов 2 с"],
        ON_FILL, ON_BORDER)

    box(draw, 950, 320, 290, 92, "Offline-сервис :8001",
        ["personal_recs.csv → персональные",
         "default_recs.csv → топ (cold start)"],
        ON_FILL, ON_BORDER)

    box(draw, 950, 442, 290, 92, "Сервис событий :8002",
        ["PUT /put  ·  POST /get",
         "история сессии в JSONL (персист.)"],
        ON_FILL, ON_BORDER)

    box(draw, 950, 564, 290, 92, "Features :8003",
        ["i2i similar_items.csv",
         "неизвестный item → пустой список"],
        ON_FILL, ON_BORDER)

    box(draw, 1300, 320, 440, 330, "Blending + fallback",
        ["• онлайн и офлайн в пропорции 2:1, дедупликация",
         "• исключение товаров текущей сессии",
         "• offline недоступен → кэш топа (degraded)",
         "• нет истории → офлайн-выдача",
         "• некорректный запрос → HTTP 422",
         "",
         "Ответ клиенту: recs, source, online_events,",
         "degraded"],
        ON_FILL, ON_BORDER)

    box(draw, 1300, 680, 440, 96, "Мониторинг",
        ["/metrics в формате Prometheus",
         "Prometheus + Grafana (dashboard.json)"],
        NOTE_FILL, NOTE_BORDER)

    # client -> gateway
    arrow(draw, [(1240, 224), (1298, 224)])
    # gateway -> services (shared vertical trunk, then three short arrows)
    draw.line([(1300, 200), (1265, 200), (1265, 610)], fill="#3C4A5A", width=3)
    arrow(draw, [(1265, 366), (1242, 366)])
    arrow(draw, [(1265, 488), (1242, 488)])
    arrow(draw, [(1265, 610), (1242, 610)])
    # services -> blending
    arrow(draw, [(1240, 366), (1298, 366)])
    arrow(draw, [(1240, 488), (1298, 488)])
    arrow(draw, [(1240, 610), (1298, 610)])
    # blending -> monitoring
    arrow(draw, [(1520, 650), (1520, 678)])

    # ---------------------------------------------------------------- storage panel
    draw.rounded_rectangle([30, 830, 1770, 1120], radius=16, outline="#C9D2DD", width=3, fill="#FCFCFD")
    draw.text((52, 846), "ХРАНЕНИЕ, ЭКСПЛУАТАЦИЯ И ЧТО ИЗМЕНЕНО ОТНОСИТЕЛЬНО РЕФЕРЕНСА",
              font=PANEL, fill="#46525F")

    box(draw, 60, 892, 520, 128, "Локальные артефакты (fastapi_service/recommendations)",
        ["CSV + NPZ + JSON — pyarrow не требуется;",
         "загружаются сервисами один раз при старте;",
         "перезапуск сервиса = обновление рекомендаций"],
        ST_FILL, ST_BORDER)

    box(draw, 620, 892, 460, 128, "PostgreSQL и S3 (опционально)",
        ["postgres_scripts/*.py — загрузка таблиц;",
         "s3_scripts/*.py — выгрузка артефактов;",
         "в локальном прогоне не используются"],
        ST_FILL, ST_BORDER)

    box(draw, 1120, 892, 620, 128, "Инженерные замены",
        ["S3 → локальные CSV  ·  Parquet → CSV  ·  CatBoost → LogisticRegression",
         "implicit.ALS → собственная реализация на NumPy",
         "Docker/FastAPI → stdlib HTTP-сервер (FastAPI-адаптер сохранён)"],
        NOTE_FILL, NOTE_BORDER)

    arrow(draw, [(660, 590), (660, 830)], color="#8A96A3", dashed=True)
    arrow(draw, [(300, 800), (300, 890)], color="#8A96A3", dashed=True)

    draw.text((60, 1140), "Пунктир — передача артефактов из офлайн-контура в сервисы; "
                          "сплошные стрелки — синхронные HTTP-вызовы.",
              font=SUB, fill=MUTED)
    return image


def main() -> None:
    out_dir = os.path.dirname(os.path.abspath(__file__))
    path = os.path.join(out_dir, "architecture.png")
    image = build()
    image.save(path, "PNG")
    print(f"Saved {path} ({image.size[0]}x{image.size[1]})")


if __name__ == "__main__":
    main()
