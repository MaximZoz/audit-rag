-- Проводки лежат отдельно от текста документов и от карточки счёта.

CREATE TABLE IF NOT EXISTS postings (
    id bigserial PRIMARY KEY,
    subject text NOT NULL,
    posted_on text,
    counterparty text,
    contract_number text,
    amount bigint NOT NULL,
    currency text NOT NULL DEFAULT 'руб.',
    note text,
    source_name text NOT NULL
);

CREATE INDEX IF NOT EXISTS postings_subject_idx ON postings (subject);
CREATE INDEX IF NOT EXISTS postings_contract_idx ON postings (subject, contract_number);
