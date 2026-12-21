-- Связи договора, допсоглашения, счёта, стороны и карточки.

CREATE TABLE IF NOT EXISTS document_links (
    id bigserial PRIMARY KEY,
    subject text NOT NULL,
    relation text NOT NULL,
    from_kind text NOT NULL,
    from_id text NOT NULL,
    to_kind text NOT NULL,
    to_id text NOT NULL,
    source_file text NOT NULL,
    evidence text NOT NULL
);

CREATE INDEX IF NOT EXISTS document_links_subject_idx ON document_links (subject);
CREATE INDEX IF NOT EXISTS document_links_file_idx ON document_links (subject, from_id, to_id);
