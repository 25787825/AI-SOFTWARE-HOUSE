-- Phase 1: Hybrid Supabase Database + Windows Local Media Storage Schema
-- Compatible with Supabase PostgreSQL and PostgreSQL 16+

CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE OR REPLACE FUNCTION set_updated_at_timestamp()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$;

-- 1. Sites (Website registry for strict multi-site isolation)
CREATE TABLE IF NOT EXISTS sites (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug TEXT NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9][a-z0-9-]{1,62}[a-z0-9]$'),
    name TEXT NOT NULL,
    domain TEXT,
    repo TEXT,
    site_type TEXT NOT NULL,
    local_folder_name TEXT NOT NULL UNIQUE CHECK (local_folder_name ~ '^[a-z0-9][a-z0-9_-]{1,62}[a-z0-9]$'),
    storage_bucket TEXT NOT NULL DEFAULT 'media-staging',
    delivery_bucket TEXT NOT NULL DEFAULT 'media-delivery',
    is_sensitive_medical BOOLEAN NOT NULL DEFAULT FALSE,
    retention_days INTEGER NOT NULL DEFAULT 2555 CHECK (retention_days >= 1),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'archived')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Seed existing managed AI Software House websites idempotently
INSERT INTO sites (slug, name, domain, repo, site_type, local_folder_name, is_sensitive_medical)
VALUES
    ('desi-hood-cars', 'Desi Hood Cars', 'https://desi-hood-cars.vercel.app', '25787825/desi-hood-cars', 'Car Selling Website', 'desi-hood-cars', FALSE),
    ('shining-stars-pre-school', 'Shining Stars Pre School', 'https://shining-stars-pre-school.vercel.app', '25787825/shining-stars-pre-school', 'School Website', 'shining-stars-pre-school', FALSE)
ON CONFLICT (slug) DO NOTHING;

-- 2. User profiles (bound to site_id and Supabase auth_user_id)
CREATE TABLE IF NOT EXISTS user_profiles (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    auth_user_id UUID UNIQUE,
    site_id UUID NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    email TEXT NOT NULL,
    full_name TEXT NOT NULL,
    phone TEXT,
    role TEXT NOT NULL DEFAULT 'consumer' CHECK (role IN ('owner', 'admin', 'staff', 'consumer', 'sync_agent')),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    mfa_verified BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (site_id, email)
);

-- 3. Customers / Consumers
CREATE TABLE IF NOT EXISTS customers (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    user_profile_id UUID REFERENCES user_profiles(id) ON DELETE SET NULL,
    external_ref TEXT,
    full_name TEXT NOT NULL,
    email TEXT,
    phone TEXT,
    customer_type TEXT NOT NULL DEFAULT 'consumer',
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    contains_phi BOOLEAN NOT NULL DEFAULT FALSE,
    retention_expires_at TIMESTAMPTZ,
    deleted_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 4. Media files (hybrid metadata for local originals and cloud delivery copies)
CREATE TABLE IF NOT EXISTS media_files (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    customer_id UUID REFERENCES customers(id) ON DELETE SET NULL,
    uploaded_by UUID REFERENCES user_profiles(id) ON DELETE SET NULL,
    original_filename TEXT NOT NULL,
    stored_filename TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    file_size_bytes BIGINT NOT NULL CHECK (file_size_bytes > 0),
    sha256_checksum TEXT NOT NULL CHECK (sha256_checksum ~ '^[0-9a-f]{64}$'),
    source_mode TEXT NOT NULL CHECK (source_mode IN ('local', 'online')),
    storage_status TEXT NOT NULL DEFAULT 'staged' CHECK (storage_status IN ('local_only', 'staged', 'synced', 'sync_failed', 'archived')),
    cloud_staging_path TEXT,
    cloud_delivery_path TEXT,
    local_relative_path TEXT,
    local_verified_at TIMESTAMPTZ,
    cloud_verified_at TIMESTAMPTZ,
    is_sensitive_medical BOOLEAN NOT NULL DEFAULT FALSE,
    auto_delete_blocked BOOLEAN NOT NULL DEFAULT TRUE,
    deleted_at TIMESTAMPTZ,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Prevent duplicate active media uploads by SHA-256 within a website
CREATE UNIQUE INDEX IF NOT EXISTS ux_media_files_site_sha256
    ON media_files (site_id, sha256_checksum)
    WHERE deleted_at IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS ux_media_files_site_stored_filename
    ON media_files (site_id, stored_filename)
    WHERE deleted_at IS NULL;

-- 5. Media sync jobs queue
CREATE TABLE IF NOT EXISTS media_sync_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    media_file_id UUID NOT NULL REFERENCES media_files(id) ON DELETE RESTRICT,
    direction TEXT NOT NULL DEFAULT 'cloud_to_local' CHECK (direction IN ('cloud_to_local', 'local_to_cloud')),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'claimed', 'downloading', 'verifying', 'completed', 'failed', 'dead_letter')),
    priority INTEGER NOT NULL DEFAULT 100,
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 5 CHECK (max_attempts >= 1),
    next_retry_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    claimed_by_agent TEXT,
    claimed_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    last_error TEXT,
    checksum_verified BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 6. Upload logs
CREATE TABLE IF NOT EXISTS upload_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    media_file_id UUID REFERENCES media_files(id) ON DELETE SET NULL,
    actor_profile_id UUID REFERENCES user_profiles(id) ON DELETE SET NULL,
    source_mode TEXT NOT NULL CHECK (source_mode IN ('local', 'online', 'sync_agent')),
    event_type TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('started', 'succeeded', 'failed', 'rejected', 'duplicate')),
    client_ip TEXT,
    file_size_bytes BIGINT,
    sha256_checksum TEXT,
    details_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 7. Fine-grained user permissions
CREATE TABLE IF NOT EXISTS user_permissions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID NOT NULL REFERENCES sites(id) ON DELETE RESTRICT,
    user_profile_id UUID NOT NULL REFERENCES user_profiles(id) ON DELETE CASCADE,
    permission_key TEXT NOT NULL,
    resource_scope TEXT NOT NULL DEFAULT 'own' CHECK (resource_scope IN ('own', 'site', 'all')),
    granted_by UUID REFERENCES user_profiles(id) ON DELETE SET NULL,
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (site_id, user_profile_id, permission_key)
);

-- 8. Security & compliance audit logs
CREATE TABLE IF NOT EXISTS audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID REFERENCES sites(id) ON DELETE RESTRICT,
    actor_profile_id UUID REFERENCES user_profiles(id) ON DELETE SET NULL,
    actor_role TEXT,
    action TEXT NOT NULL,
    resource_type TEXT NOT NULL,
    resource_id TEXT,
    outcome TEXT NOT NULL CHECK (outcome IN ('allowed', 'denied', 'error')),
    ip_address TEXT,
    user_agent TEXT,
    details_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 9. Windows sync agent heartbeats
CREATE TABLE IF NOT EXISTS sync_agent_heartbeats (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_id TEXT NOT NULL UNIQUE,
    hostname TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'online' CHECK (status IN ('online', 'offline', 'degraded')),
    poll_interval_seconds INTEGER NOT NULL DEFAULT 30,
    last_poll_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_sync_at TIMESTAMPTZ,
    pending_jobs_seen INTEGER NOT NULL DEFAULT 0,
    local_storage_bytes BIGINT NOT NULL DEFAULT 0,
    disk_free_bytes BIGINT NOT NULL DEFAULT 0,
    last_error TEXT,
    version TEXT NOT NULL DEFAULT '1.0.0',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 10. Backup & recovery verification runs
CREATE TABLE IF NOT EXISTS backup_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    site_id UUID REFERENCES sites(id) ON DELETE SET NULL,
    backup_type TEXT NOT NULL CHECK (backup_type IN ('local_media', 'cloud_db', 'full_recovery_test')),
    status TEXT NOT NULL DEFAULT 'running' CHECK (status IN ('running', 'succeeded', 'failed', 'verified')),
    backup_location TEXT NOT NULL,
    file_count INTEGER NOT NULL DEFAULT 0,
    total_bytes BIGINT NOT NULL DEFAULT 0,
    manifest_sha256 TEXT,
    recovery_verified BOOLEAN NOT NULL DEFAULT FALSE,
    verified_at TIMESTAMPTZ,
    error_message TEXT,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Indexes for isolation, polling, and dashboard filtering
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

-- Updated-at triggers
DROP TRIGGER IF EXISTS trg_sites_updated_at ON sites;
CREATE TRIGGER trg_sites_updated_at BEFORE UPDATE ON sites
    FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();

DROP TRIGGER IF EXISTS trg_user_profiles_updated_at ON user_profiles;
CREATE TRIGGER trg_user_profiles_updated_at BEFORE UPDATE ON user_profiles
    FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();

DROP TRIGGER IF EXISTS trg_customers_updated_at ON customers;
CREATE TRIGGER trg_customers_updated_at BEFORE UPDATE ON customers
    FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();

DROP TRIGGER IF EXISTS trg_media_files_updated_at ON media_files;
CREATE TRIGGER trg_media_files_updated_at BEFORE UPDATE ON media_files
    FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();

DROP TRIGGER IF EXISTS trg_media_sync_jobs_updated_at ON media_sync_jobs;
CREATE TRIGGER trg_media_sync_jobs_updated_at BEFORE UPDATE ON media_sync_jobs
    FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();

DROP TRIGGER IF EXISTS trg_sync_agent_heartbeats_updated_at ON sync_agent_heartbeats;
CREATE TRIGGER trg_sync_agent_heartbeats_updated_at BEFORE UPDATE ON sync_agent_heartbeats
    FOR EACH ROW EXECUTE FUNCTION set_updated_at_timestamp();
