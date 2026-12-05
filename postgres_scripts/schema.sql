-- Schema of the recommendation store.
--
-- Table names follow the reference project (Airflow DAGs load default_recs, online_recs and
-- candidates_ranked), the mapping to the pipeline artefacts is:
--
--   catalog.csv         -> catalog
--   default_recs.csv    -> default_recs        (топ популярных, фолбэк холодного старта)
--   personal_recs.csv   -> candidates_ranked   (персональные рекомендации после ранжирования)
--   similar_items.csv   -> online_recs         (item-to-item для онлайн-выдачи)
--
-- Apply with:
--   psql -d recsys -f postgres_scripts/schema.sql

CREATE TABLE IF NOT EXISTS catalog (
    item_id      BIGINT PRIMARY KEY,
    category_id  BIGINT      NOT NULL,
    parent_id    BIGINT      NOT NULL,
    available    SMALLINT    NOT NULL,
    price        NUMERIC(14, 2)
);

CREATE TABLE IF NOT EXISTS default_recs (
    id              INTEGER,
    item_id         BIGINT,
    items_selected  INTEGER,
    score           DOUBLE PRECISION,
    rank            INTEGER
);

CREATE TABLE IF NOT EXISTS candidates_ranked (
    user_id   BIGINT,
    item_id   BIGINT,
    rank      INTEGER,
    cb_score  DOUBLE PRECISION,
    PRIMARY KEY (user_id, item_id)
);

CREATE TABLE IF NOT EXISTS online_recs (
    id       INTEGER,
    rec_id   INTEGER,
    itemid_1 BIGINT,
    itemid_2 BIGINT,
    score    DOUBLE PRECISION
);

-- Serving queries: personal top-k by user, similar items by source item, popular top by rank.
CREATE INDEX IF NOT EXISTS candidates_ranked_user_rank_idx
    ON candidates_ranked (user_id, rank);

CREATE INDEX IF NOT EXISTS online_recs_item_score_idx
    ON online_recs (itemid_1, score DESC);

CREATE INDEX IF NOT EXISTS default_recs_rank_idx
    ON default_recs (rank);
