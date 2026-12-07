CREATE TABLE IF NOT EXISTS access_log_imports (
    content_hash TEXT PRIMARY KEY,
    file_name TEXT NOT NULL,
    imported_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS access_log_entries (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    content_hash TEXT NOT NULL REFERENCES access_log_imports (content_hash),
    source_system TEXT NOT NULL,
    occurred_at TIMESTAMPTZ NOT NULL,
    http_method TEXT NOT NULL,
    request_path TEXT NOT NULL,
    status_code SMALLINT NOT NULL CHECK (status_code BETWEEN 100 AND 599)
);
