-- SQLite parity schema for Hybrid Supabase Database + Windows Local Media Storage
-- Mirrors supabase/migrations/001_hybrid_storage_schema.sql

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sites (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    domain TEXT,
    repo TEXT,
    site_type TEXT NOT NULL,
    local_folder_name TEXT NOT NULL UNIQUE,
    storage_bucket TEXT NOT NULL DEFAULT 'media-staging',
    delivery_bucket TEXT NOT NULL DEFAULT 'media-delivery',
    is_sensitive_medical INTEGER NOT NULL DEFAULT 0,
    retention_days INTEGER NOT NULL DEFAULT 2555,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'archived')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_profiles (
    id TEXT PRIMARY KEY,
    auth_user_id TEXT UNIQUE,
    site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    email TEXT NOT NULL,
    full_name TEXT NOT NULL,
    phone TEXT,
    role TEXT NOT NULL DEFAULT 'consumer' CHECK (role IN ('owner', 'admin', 'staff', 'consumer', 'sync_agent')),
    is_active INTEGER NOT NULL DEFAULT 1,
    mfa_verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (site_id, email)
);

CREATE TABLE IF NOT EXISTS customers (
    id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    user_profile_id TEXT REFERENCES user_profiles(id) ON DELETE SET NULL,
    external_ref TEXT,
    full_name TEXT NOT NULL,
    email TEXT,
    phone TEXT,
    customer_type TEXT NOT NULL DEFAULT 'consumer',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    contains_phi INTEGER NOT NULL DEFAULT 0,
    retention_expires_at TEXT,
    deleted_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS media_files (
    id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    customer_id TEXT REFERENCES customers(id) ON DELETE SET NULL,
    uploaded_by TEXT REFERENCES user_profiles(id) ON DELETE SET NULL,
    original_filename TEXT NOT NULL,
    stored_filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    file_size_bytes INTEGER NOT NULL CHECK (file_size_bytes > 0),
    sha256_checksum TEXT NOT NULL CHECK (length(sha256_checksum) = 64),
    source_mode TEXT NOT NULL CHECK (source_mode IN ('local', 'online')),
    storage_status TEXT NOT NULL DEFAULT 'staged' CHECK (storage_status IN ('local_only', 'staged', 'synced', 'sync_failed', 'archived')),
    cloud_staging_path TEXT,
    cloud_delivery_path TEXT,
    local_relative_path TEXT,
    local_verified_at TEXT,
    cloud_verified_at TEXT,
    is_sensitive_medical INTEGER NOT NULL DEFAULT 0,
    auto_delete_blocked INTEGER NOT NULL DEFAULT 1,
    deleted_at TEXT,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_media_files_site_sha256
    ON media_files (site_id, sha256_checksum)
    WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ux_media_files_site_stored_filename
    ON media_files (site_id, stored_filename)
    WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS media_sync_jobs (
    id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    media_file_id TEXT NOT NULL REFERENCES media_files(id) ON DELETE RESTRICT,
    direction TEXT NOT NULL DEFAULT 'cloud_to_local' CHECK (direction IN ('cloud_to_local', 'local_to_cloud')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'claimed', 'downloading', 'verifying', 'completed', 'failed', 'dead_letter')),
    priority INTEGER NOT NULL DEFAULT 100,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    next_retry_at TEXT NOT NULL,
    claimed_by_agent TEXT,
    claimed_at TEXT,
    completed_at TEXT,
    last_error TEXT,
    checksum_verified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS upload_logs (
    id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    media_file_id TEXT REFERENCES media_files(id) ON DELETE SET NULL,
    actor_profile_id TEXT REFERENCES user_profiles(id) ON DELETE SET NULL,
    source_mode TEXT NOT NULL CHECK (source_mode IN ('local', 'online', 'sync_agent')),
    event_type TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('started', 'succeeded', 'failed', 'rejected', 'duplicate')),
    client_ip TEXT,
    file_size_bytes INTEGER,
    sha256_checksum TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user_permissions (
    id TEXT PRIMARY KEY,
    site_id TEXT NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    user_profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE CASCADE,
    permission_key TEXT NOT NULL,
    resource_scope TEXT NOT NULL DEFAULT 'own' CHECK (resource_scope IN ('own', 'site', 'all')),
    granted_by TEXT REFERENCES user_profiles(id) ON DELETE SET NULL,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (site_id, user_profile_id, permission_key)
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id TEXT PRIMARY KEY,
    site_id TEXT REFERENCES sites(id) ON DELETE RESTRICT,
    actor_profile_id TEXT REFERENCES user_profiles(id) ON DELETE SET NULL,
    actor_role TEXT,
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT,
    outcome TEXT NOT NULL CHECK (outcome IN ('allowed', 'denied', 'error')),
    ip_address TEXT,
    user_agent TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_agent_heartbeats (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL UNIQUE,
    hostname TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'online' CHECK (status IN ('online', 'offline', 'degraded')),
    poll_interval_seconds INTEGER NOT NULL DEFAULT 30,
    last_poll_at TEXT NOT NULL,
    last_sync_at TEXT,
    pending_jobs_seen INTEGER NOT NULL DEFAULT 0,
    local_storage_bytes INTEGER NOT NULL DEFAULT 0,
    disk_free_bytes INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    version TEXT NOT NULL DEFAULT '1.0.0',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS backup_runs (
    id TEXT PRIMARY KEY,
    site_id TEXT REFERENCES sites(id) ON DELETE SET NULL,
    backup_type TEXT NOT NULL CHECK (backup_type IN ('local_media', 'cloud_db', 'full_recovery_test')),
    status TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'succeeded', 'failed', 'verified')),
    backup_location TEXT NOT NULL,
    file_count INTEGER NOT NULL DEFAULT 0,
    total_bytes INTEGER NOT NULL DEFAULT 0,
    manifest_sha256 TEXT,
    recovery_verified INTEGER NOT NULL DEFAULT 0,
    verified_at TEXT,
    error_message TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_profiles_site_role ON user_profiles (site_id, role);
CREATE INDEX IF NOT EXISTS idx_customers_site_created ON customers (site_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_customers_profile ON customers (user_profile_id);
CREATE INDEX IF NOT EXISTS idx_media_files_site_status_created ON media_files (site_id, storage_status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_files_customer ON media_files (customer_id);
CREATE INDEX IF NOT EXISTS idx_media_sync_jobs_poll ON media_sync_jobs (status, next_retry_at, priority);
CREATE INDEX IF NOT EXISTS idx_media_sync_jobs_site_status ON media_sync_jobs (site_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_sync_jobs_media_file ON media_sync_jobs (media_file_id);
CREATE INDEX IF NOT EXISTS idx_upload_logs_site_created ON upload_logs (site_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_user_permissions_profile ON user_permissions (user_profile_id, site_id);
CREATE INDEX IF NOT EXISTS idx_audit_logs_site_created ON audit_logs (site_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_backup_runs_type_created ON backup_runs (backup_type, created_at DESC);
