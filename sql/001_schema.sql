-- Каркас хранения. Текст документа живёт здесь.
-- Векторы в эту базу не пишутся: они лежат в Qdrant и ссылаются на chunk id.

CREATE TABLE documents (
    id bigserial PRIMARY KEY,
    file_name text NOT NULL,
    department text,
    status text NOT NULL CHECK (status IN ('accepted', 'processing', 'ready', 'unreadable')),
    content_hash text,
    body text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE chunks (
    id bigserial PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    position integer NOT NULL,
    content text NOT NULL,
    search_vector tsvector GENERATED ALWAYS AS (to_tsvector('russian', content)) STORED,
    UNIQUE (document_id, position)
);

CREATE INDEX chunks_search_idx ON chunks USING gin (search_vector);
CREATE INDEX chunks_document_idx ON chunks (document_id);

CREATE TABLE entities (
    id bigserial PRIMARY KEY,
    document_id bigint NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    chunk_id bigint REFERENCES chunks (id) ON DELETE CASCADE,
    entity_type text NOT NULL,
    value text NOT NULL,
    confidence text NOT NULL CHECK (confidence IN ('high', 'low'))
);

CREATE INDEX entities_lookup_idx ON entities (entity_type, value);
CREATE INDEX entities_document_idx ON entities (document_id);

CREATE TABLE document_access (
    document_id bigint NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    subject text NOT NULL,
    PRIMARY KEY (document_id, subject)
);
