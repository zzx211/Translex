PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS folders (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_folders_name_nocase ON folders(name COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS idx_folders_sort ON folders(sort_order, created_at);

CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    folder_id TEXT REFERENCES folders(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    file_path TEXT NOT NULL,
    file_size INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    page_count INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'not_started' CHECK(status IN ('not_started','translating','paused','completed','failed')),
    parse_status TEXT NOT NULL DEFAULT 'pending' CHECK(parse_status IN ('pending','parsing','ready','failed')),
    error_message TEXT,
    notes TEXT NOT NULL DEFAULT '',
    authors TEXT NOT NULL DEFAULT '',
    doi TEXT NOT NULL DEFAULT '',
    toc_json TEXT NOT NULL DEFAULT '[]',
    title_manually_set INTEGER NOT NULL DEFAULT 0,
    total_sentences INTEGER NOT NULL DEFAULT 0,
    translated_sentences INTEGER NOT NULL DEFAULT 0,
    completed_pages INTEGER NOT NULL DEFAULT 0,
    failed_pages INTEGER NOT NULL DEFAULT 0,
    completion_confirmed INTEGER NOT NULL DEFAULT 0,
    last_page INTEGER NOT NULL DEFAULT 1,
    scroll_ratio REAL NOT NULL DEFAULT 0,
    last_read_at TEXT,
    deleted_at TEXT,
    pre_trash_status TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_documents_folder ON documents(folder_id, deleted_at);
CREATE INDEX IF NOT EXISTS idx_documents_last_read ON documents(last_read_at);
CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status, deleted_at);

CREATE TABLE IF NOT EXISTS pages (
    page_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    width REAL,
    height REAL,
    raw_text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','translating','completed','failed')),
    sentence_count INTEGER NOT NULL DEFAULT 0,
    completed_sentences INTEGER NOT NULL DEFAULT 0,
    error_message TEXT,
    priority INTEGER NOT NULL DEFAULT 0,
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(document_id, page_number)
);
CREATE INDEX IF NOT EXISTS idx_pages_doc_order ON pages(document_id, priority DESC, page_number);

CREATE TABLE IF NOT EXISTS paragraphs (
    paragraph_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    end_page_number INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'paragraph',
    order_index INTEGER NOT NULL,
    source_text TEXT NOT NULL,
    bbox_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_paragraphs_doc_order ON paragraphs(document_id, page_number, order_index);

CREATE TABLE IF NOT EXISTS sentences (
    sentence_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    end_page_number INTEGER NOT NULL,
    paragraph_id TEXT REFERENCES paragraphs(paragraph_id) ON DELETE SET NULL,
    page_id TEXT NOT NULL REFERENCES pages(page_id) ON DELETE CASCADE,
    order_index INTEGER NOT NULL,
    sentence_index INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'paragraph',
    source_text TEXT NOT NULL,
    bbox_json TEXT,
    machine_translation TEXT,
    edited_translation TEXT,
    final_translation TEXT,
    is_manually_edited INTEGER NOT NULL DEFAULT 0 CHECK(is_manually_edited IN (0,1)),
    revision INTEGER NOT NULL DEFAULT 0,
    translation_status TEXT NOT NULL DEFAULT 'pending' CHECK(translation_status IN ('pending','translating','completed','failed','preserved')),
    warning TEXT,
    retry_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sentences_doc_page_order ON sentences(document_id, page_number, order_index);
CREATE INDEX IF NOT EXISTS idx_sentences_page_status ON sentences(page_id, translation_status);
CREATE INDEX IF NOT EXISTS idx_sentences_paragraph ON sentences(paragraph_id);

CREATE TABLE IF NOT EXISTS sentence_page_refs (
    sentence_id TEXT NOT NULL REFERENCES sentences(sentence_id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    segment_text TEXT NOT NULL,
    PRIMARY KEY(sentence_id, page_number)
);
CREATE INDEX IF NOT EXISTS idx_sentence_page_refs_page ON sentence_page_refs(page_number);

CREATE TABLE IF NOT EXISTS alignment_groups (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    paragraph_id TEXT,
    source_sentence_ids TEXT NOT NULL,
    custom_translation TEXT,
    order_index REAL NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alignment_groups_page ON alignment_groups(document_id, page_number, order_index);

CREATE TABLE IF NOT EXISTS alignment_history (
    id TEXT PRIMARY KEY,
    group_id TEXT NOT NULL,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    old_text TEXT,
    new_text TEXT,
    source TEXT NOT NULL DEFAULT 'group_edit',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alignment_history_group ON alignment_history(group_id, created_at DESC);

CREATE TABLE IF NOT EXISTS translation_tasks (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','paused','completed','failed','cancelled')),
    pause_reason TEXT,
    priority INTEGER NOT NULL DEFAULT 0,
    current_page INTEGER,
    completed_pages INTEGER NOT NULL DEFAULT 0,
    failed_pages INTEGER NOT NULL DEFAULT 0,
    total_pages INTEGER NOT NULL DEFAULT 0,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    worker_id TEXT,
    heartbeat_at TEXT,
    started_at TEXT,
    finished_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_one_active_per_doc
    ON translation_tasks(document_id) WHERE status IN ('queued','running','paused');
CREATE INDEX IF NOT EXISTS idx_tasks_status ON translation_tasks(status, priority DESC, created_at);

CREATE TABLE IF NOT EXISTS parse_jobs (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','running','completed','failed','cancelled')),
    error_message TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_parse_one_active_per_doc
    ON parse_jobs(document_id) WHERE status IN ('queued','running');
CREATE INDEX IF NOT EXISTS idx_parse_jobs_status ON parse_jobs(status, created_at);

CREATE TABLE IF NOT EXISTS glossary_terms (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL CHECK(scope IN ('global','document')),
    document_id TEXT REFERENCES documents(id) ON DELETE CASCADE,
    source_term TEXT NOT NULL,
    target_term TEXT NOT NULL,
    confirmed INTEGER NOT NULL DEFAULT 1 CHECK(confirmed IN (0,1)),
    occurrences INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_glossary_global_unique
    ON glossary_terms(lower(source_term)) WHERE scope = 'global';
CREATE UNIQUE INDEX IF NOT EXISTS idx_glossary_doc_unique
    ON glossary_terms(document_id, lower(source_term)) WHERE scope = 'document';
CREATE INDEX IF NOT EXISTS idx_glossary_doc ON glossary_terms(scope, document_id);

CREATE TABLE IF NOT EXISTS edit_history (
    id TEXT PRIMARY KEY,
    sentence_id TEXT NOT NULL REFERENCES sentences(sentence_id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    source TEXT NOT NULL,
    old_text TEXT,
    new_text TEXT,
    old_final_translation TEXT,
    new_final_translation TEXT,
    old_edited_translation TEXT,
    new_edited_translation TEXT,
    old_is_manually_edited INTEGER,
    new_is_manually_edited INTEGER,
    old_machine_translation TEXT,
    new_machine_translation TEXT,
    note TEXT,
    undone INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_edit_history_sentence ON edit_history(sentence_id, created_at DESC);

CREATE TABLE IF NOT EXISTS reading_sessions (
    id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    client_session_id TEXT NOT NULL DEFAULT '',
    page_number INTEGER NOT NULL DEFAULT 1,
    started_at TEXT NOT NULL,
    last_active_at TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL DEFAULT 0,
    UNIQUE(document_id, client_session_id)
);
CREATE INDEX IF NOT EXISTS idx_reading_sessions_doc ON reading_sessions(document_id, started_at DESC);

CREATE TABLE IF NOT EXISTS figure_labels (
    label_id TEXT PRIMARY KEY,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    bbox_json TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT 'vector',
    source_text TEXT NOT NULL,
    translation TEXT,
    is_manually_edited INTEGER NOT NULL DEFAULT 0,
    bg_color_json TEXT,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_figure_labels_doc_page ON figure_labels(document_id, page_number);
