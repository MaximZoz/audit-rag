-- Исходный файл нужен, чтобы после приёма прочитать PDF, DOCX и скан.
ALTER TABLE documents ADD COLUMN IF NOT EXISTS source_bytes bytea;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS extraction_mode text;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS parse_quality double precision;
