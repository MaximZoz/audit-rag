-- Дополнение каркаса: путь файла и трасса вопроса.
ALTER TABLE documents ADD COLUMN IF NOT EXISTS source_path text;

CREATE TABLE IF NOT EXISTS query_traces (
    id bigserial PRIMARY KEY,
    subject text NOT NULL,
    question text NOT NULL,
    passes integer NOT NULL,
    answer_tokens integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
