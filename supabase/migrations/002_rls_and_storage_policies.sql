-- Phase 1 & Phase 6: Row Level Security (RLS), Website Isolation, Medical Privacy & Private Storage Buckets
-- Works on both Supabase (auth.jwt()/request.jwt.claims) and standalone PostgreSQL 16 (request.jwt.claims).

CREATE OR REPLACE FUNCTION app_jwt_claims()
RETURNS JSONB
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    raw_claims TEXT;
BEGIN
    raw_claims := current_setting('request.jwt.claims', true);
    IF raw_claims IS NULL OR btrim(raw_claims) = '' THEN
        RETURN '{}'::jsonb;
    END IF;
    RETURN raw_claims::jsonb;
EXCEPTION WHEN OTHERS THEN
    RETURN '{}'::jsonb;
END;
$$;

CREATE OR REPLACE FUNCTION app_current_auth_uid()
RETURNS UUID
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    sub_text TEXT;
BEGIN
    sub_text := COALESCE(
        NULLIF(app_jwt_claims() ->> 'sub', ''),
        NULLIF(current_setting('app.current_auth_uid', true), '')
    );
    IF sub_text IS NULL THEN
        RETURN NULL;
    END IF;
    RETURN sub_text::uuid;
EXCEPTION WHEN OTHERS THEN
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION app_current_site_id()
RETURNS UUID
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    site_text TEXT;
BEGIN
    site_text := COALESCE(
        NULLIF(app_jwt_claims() ->> 'site_id', ''),
        NULLIF(app_jwt_claims() -> 'app_metadata' ->> 'site_id', ''),
        NULLIF(current_setting('app.current_site_id', true), '')
    );
    IF site_text IS NULL THEN
        RETURN NULL;
    END IF;
    RETURN site_text::uuid;
EXCEPTION WHEN OTHERS THEN
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION app_current_role()
RETURNS TEXT
LANGUAGE sql
STABLE
AS $$
    SELECT COALESCE(
        NULLIF(app_jwt_claims() ->> 'app_role', ''),
        NULLIF(app_jwt_claims() -> 'app_metadata' ->> 'role', ''),
        NULLIF(current_setting('app.current_role', true), ''),
        'anonymous'
    );
$$;

CREATE OR REPLACE FUNCTION app_current_profile_id()
RETURNS UUID
LANGUAGE plpgsql
STABLE
AS $$
DECLARE
    pid_text TEXT;
    uid_val UUID;
    found_id UUID;
BEGIN
    pid_text := NULLIF(current_setting('app.current_profile_id', true), '');
    IF pid_text IS NOT NULL THEN
        RETURN pid_text::uuid;
    END IF;

    uid_val := app_current_auth_uid();
    IF uid_val IS NULL THEN
        RETURN NULL;
    END IF;

    SELECT id INTO found_id
    FROM user_profiles
    WHERE auth_user_id = uid_val AND is_active = TRUE
    LIMIT 1;
    RETURN found_id;
EXCEPTION WHEN OTHERS THEN
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION app_is_mfa_verified()
RETURNS BOOLEAN
LANGUAGE sql
STABLE
AS $$
    SELECT COALESCE(
        (app_jwt_claims() ->> 'aal') = 'aal2',
        LOWER(COALESCE(current_setting('app.mfa_verified', true), 'false')) = 'true',
        FALSE
    );
$$;

CREATE OR REPLACE FUNCTION app_has_permission(target_site UUID, perm_key TEXT)
RETURNS BOOLEAN
LANGUAGE sql
STABLE
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM user_permissions up
        WHERE up.user_profile_id = app_current_profile_id()
          AND up.site_id = target_site
          AND up.permission_key = perm_key
          AND (up.expires_at IS NULL OR up.expires_at > NOW())
    );
$$;

-- Enable & force RLS across all hybrid storage tables
ALTER TABLE sites ENABLE ROW LEVEL SECURITY;
ALTER TABLE sites FORCE ROW LEVEL SECURITY;

ALTER TABLE user_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_profiles FORCE ROW LEVEL SECURITY;

ALTER TABLE customers ENABLE ROW LEVEL SECURITY;
ALTER TABLE customers FORCE ROW LEVEL SECURITY;

ALTER TABLE media_files ENABLE ROW LEVEL SECURITY;
ALTER TABLE media_files FORCE ROW LEVEL SECURITY;

ALTER TABLE media_sync_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE media_sync_jobs FORCE ROW LEVEL SECURITY;

ALTER TABLE upload_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE upload_logs FORCE ROW LEVEL SECURITY;

ALTER TABLE user_permissions ENABLE ROW LEVEL SECURITY;
ALTER TABLE user_permissions FORCE ROW LEVEL SECURITY;

ALTER TABLE audit_logs ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit_logs FORCE ROW LEVEL SECURITY;

ALTER TABLE sync_agent_heartbeats ENABLE ROW LEVEL SECURITY;
ALTER TABLE sync_agent_heartbeats FORCE ROW LEVEL SECURITY;

ALTER TABLE backup_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE backup_runs FORCE ROW LEVEL SECURITY;

-- SITES policies
DROP POLICY IF EXISTS p_sites_select ON sites;
CREATE POLICY p_sites_select ON sites
    FOR SELECT
    USING (
        app_current_role() IN ('owner', 'sync_agent')
        OR id = app_current_site_id()
    );

DROP POLICY IF EXISTS p_sites_owner_manage ON sites;
CREATE POLICY p_sites_owner_manage ON sites
    FOR ALL
    USING (app_current_role() = 'owner')
    WITH CHECK (app_current_role() = 'owner');

-- USER PROFILES policies
DROP POLICY IF EXISTS p_user_profiles_select ON user_profiles;
CREATE POLICY p_user_profiles_select ON user_profiles
    FOR SELECT
    USING (
        app_current_role() = 'owner'
        OR (
            site_id = app_current_site_id()
            AND (
                app_current_role() IN ('admin', 'staff')
                OR id = app_current_profile_id()
                OR auth_user_id = app_current_auth_uid()
            )
        )
    );

DROP POLICY IF EXISTS p_user_profiles_manage ON user_profiles;
CREATE POLICY p_user_profiles_manage ON user_profiles
    FOR ALL
    USING (
        app_current_role() = 'owner'
        OR (app_current_role() = 'admin' AND site_id = app_current_site_id())
    )
    WITH CHECK (
        app_current_role() = 'owner'
        OR (app_current_role() = 'admin' AND site_id = app_current_site_id())
    );

-- CUSTOMERS policies (website isolation + own-record consumer isolation + medical PHI gate)
DROP POLICY IF EXISTS p_customers_select ON customers;
CREATE POLICY p_customers_select ON customers
    FOR SELECT
    USING (
        deleted_at IS NULL
        AND (
            app_current_role() = 'owner'
            OR (
                site_id = app_current_site_id()
                AND (
                    app_current_role() IN ('admin', 'staff')
                    OR user_profile_id = app_current_profile_id()
                )
            )
        )
        AND (
            contains_phi = FALSE
            OR (app_has_permission(site_id, 'medical.read') AND app_is_mfa_verified())
            OR app_current_role() = 'owner'
        )
    );

DROP POLICY IF EXISTS p_customers_insert ON customers;
CREATE POLICY p_customers_insert ON customers
    FOR INSERT
    WITH CHECK (
        (
            app_current_role() = 'owner'
            OR (
                site_id = app_current_site_id()
                AND (
                    app_current_role() IN ('admin', 'staff')
                    OR (app_current_role() = 'consumer' AND user_profile_id = app_current_profile_id())
                )
            )
        )
        AND (
            contains_phi = FALSE
            OR app_current_role() = 'owner'
            OR (app_has_permission(site_id, 'medical.write') AND app_is_mfa_verified())
        )
    );

DROP POLICY IF EXISTS p_customers_update ON customers;
CREATE POLICY p_customers_update ON customers
    FOR UPDATE
    USING (
        app_current_role() = 'owner'
        OR (
            site_id = app_current_site_id()
            AND (
                app_current_role() IN ('admin', 'staff')
                OR user_profile_id = app_current_profile_id()
            )
        )
    )
    WITH CHECK (
        app_current_role() = 'owner'
        OR (
            site_id = app_current_site_id()
            AND (
                app_current_role() IN ('admin', 'staff')
                OR user_profile_id = app_current_profile_id()
            )
        )
    );

-- MEDIA FILES policies
DROP POLICY IF EXISTS p_media_files_select ON media_files;
CREATE POLICY p_media_files_select ON media_files
    FOR SELECT
    USING (
        deleted_at IS NULL
        AND (
            app_current_role() IN ('owner', 'sync_agent')
            OR (
                site_id = app_current_site_id()
                AND (
                    app_current_role() IN ('admin', 'staff')
                    OR uploaded_by = app_current_profile_id()
                    OR EXISTS (
                        SELECT 1 FROM customers c
                        WHERE c.id = media_files.customer_id
                          AND c.site_id = app_current_site_id()
                          AND c.user_profile_id = app_current_profile_id()
                    )
                )
            )
        )
        AND (
            is_sensitive_medical = FALSE
            OR app_current_role() IN ('owner', 'sync_agent')
            OR (app_has_permission(site_id, 'medical.read') AND app_is_mfa_verified())
        )
    );

DROP POLICY IF EXISTS p_media_files_insert ON media_files;
CREATE POLICY p_media_files_insert ON media_files
    FOR INSERT
    WITH CHECK (
        (
            app_current_role() = 'owner'
            OR (
                site_id = app_current_site_id()
                AND app_current_role() IN ('admin', 'staff', 'consumer')
                AND (uploaded_by IS NULL OR uploaded_by = app_current_profile_id())
            )
        )
        AND (
            is_sensitive_medical = FALSE
            OR app_current_role() = 'owner'
            OR (app_has_permission(site_id, 'medical.write') AND app_is_mfa_verified())
        )
    );

DROP POLICY IF EXISTS p_media_files_update ON media_files;
CREATE POLICY p_media_files_update ON media_files
    FOR UPDATE
    USING (
        app_current_role() IN ('owner', 'sync_agent')
        OR (site_id = app_current_site_id() AND app_current_role() IN ('admin', 'staff'))
    )
    WITH CHECK (
        app_current_role() IN ('owner', 'sync_agent')
        OR (site_id = app_current_site_id() AND app_current_role() IN ('admin', 'staff'))
    );

-- MEDIA SYNC JOBS policies
DROP POLICY IF EXISTS p_sync_jobs_select ON media_sync_jobs;
CREATE POLICY p_sync_jobs_select ON media_sync_jobs
    FOR SELECT
    USING (
        app_current_role() IN ('owner', 'sync_agent')
        OR (site_id = app_current_site_id() AND app_current_role() IN ('admin', 'staff'))
    );

DROP POLICY IF EXISTS p_sync_jobs_insert ON media_sync_jobs;
CREATE POLICY p_sync_jobs_insert ON media_sync_jobs
    FOR INSERT
    WITH CHECK (
        app_current_role() = 'owner'
        OR (site_id = app_current_site_id() AND app_current_role() IN ('admin', 'staff', 'consumer'))
    );

DROP POLICY IF EXISTS p_sync_jobs_update ON media_sync_jobs;
CREATE POLICY p_sync_jobs_update ON media_sync_jobs
    FOR UPDATE
    USING (
        app_current_role() IN ('owner', 'sync_agent')
        OR (site_id = app_current_site_id() AND app_current_role() = 'admin')
    )
    WITH CHECK (
        app_current_role() IN ('owner', 'sync_agent')
        OR (site_id = app_current_site_id() AND app_current_role() = 'admin')
    );

-- UPLOAD LOGS policies
DROP POLICY IF EXISTS p_upload_logs_select ON upload_logs;
CREATE POLICY p_upload_logs_select ON upload_logs
    FOR SELECT
    USING (
        app_current_role() IN ('owner', 'sync_agent')
        OR (
            site_id = app_current_site_id()
            AND (app_current_role() IN ('admin', 'staff') OR actor_profile_id = app_current_profile_id())
        )
    );

DROP POLICY IF EXISTS p_upload_logs_insert ON upload_logs;
CREATE POLICY p_upload_logs_insert ON upload_logs
    FOR INSERT
    WITH CHECK (
        app_current_role() IN ('owner', 'sync_agent')
        OR (site_id = app_current_site_id() AND app_current_role() IN ('admin', 'staff', 'consumer'))
    );

-- USER PERMISSIONS policies
DROP POLICY IF EXISTS p_user_permissions_select ON user_permissions;
CREATE POLICY p_user_permissions_select ON user_permissions
    FOR SELECT
    USING (
        app_current_role() = 'owner'
        OR (
            site_id = app_current_site_id()
            AND (app_current_role() = 'admin' OR user_profile_id = app_current_profile_id())
        )
    );

DROP POLICY IF EXISTS p_user_permissions_manage ON user_permissions;
CREATE POLICY p_user_permissions_manage ON user_permissions
    FOR ALL
    USING (
        app_current_role() = 'owner'
        OR (app_current_role() = 'admin' AND site_id = app_current_site_id())
    )
    WITH CHECK (
        app_current_role() = 'owner'
        OR (app_current_role() = 'admin' AND site_id = app_current_site_id())
    );

-- AUDIT LOGS policies (append-only for authorized roles)
DROP POLICY IF EXISTS p_audit_logs_select ON audit_logs;
CREATE POLICY p_audit_logs_select ON audit_logs
    FOR SELECT
    USING (
        app_current_role() = 'owner'
        OR (site_id = app_current_site_id() AND app_current_role() = 'admin')
    );

DROP POLICY IF EXISTS p_audit_logs_insert ON audit_logs;
CREATE POLICY p_audit_logs_insert ON audit_logs
    FOR INSERT
    WITH CHECK (
        app_current_role() IN ('owner', 'admin', 'staff', 'consumer', 'sync_agent')
    );

-- SYNC AGENT HEARTBEATS & BACKUP RUNS policies
DROP POLICY IF EXISTS p_heartbeats_select ON sync_agent_heartbeats;
CREATE POLICY p_heartbeats_select ON sync_agent_heartbeats
    FOR SELECT
    USING (app_current_role() IN ('owner', 'admin', 'staff', 'sync_agent'));

DROP POLICY IF EXISTS p_heartbeats_manage ON sync_agent_heartbeats;
CREATE POLICY p_heartbeats_manage ON sync_agent_heartbeats
    FOR ALL
    USING (app_current_role() IN ('owner', 'sync_agent'))
    WITH CHECK (app_current_role() IN ('owner', 'sync_agent'));

DROP POLICY IF EXISTS p_backup_runs_select ON backup_runs;
CREATE POLICY p_backup_runs_select ON backup_runs
    FOR SELECT
    USING (
        app_current_role() = 'owner'
        OR (app_current_role() IN ('admin', 'staff', 'sync_agent') AND (site_id IS NULL OR site_id = app_current_site_id()))
    );

DROP POLICY IF EXISTS p_backup_runs_manage ON backup_runs;
CREATE POLICY p_backup_runs_manage ON backup_runs
    FOR ALL
    USING (app_current_role() IN ('owner', 'sync_agent'))
    WITH CHECK (app_current_role() IN ('owner', 'sync_agent'));

-- Supabase Storage private buckets & RLS policies (skipped cleanly when running on standalone PostgreSQL)
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.tables
        WHERE table_schema = 'storage' AND table_name = 'buckets'
    ) THEN
        INSERT INTO storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
        VALUES
            ('media-staging', 'media-staging', FALSE, 10485760, ARRAY['image/jpeg', 'image/png', 'image/webp', 'image/gif']),
            ('media-delivery', 'media-delivery', FALSE, 10485760, ARRAY['image/jpeg', 'image/png', 'image/webp', 'image/gif'])
        ON CONFLICT (id) DO UPDATE
        SET public = FALSE,
            file_size_limit = EXCLUDED.file_size_limit,
            allowed_mime_types = EXCLUDED.allowed_mime_types;

        EXECUTE 'DROP POLICY IF EXISTS p_storage_media_site_read ON storage.objects';
        EXECUTE $pol$
            CREATE POLICY p_storage_media_site_read ON storage.objects
            FOR SELECT
            USING (
                bucket_id IN ('media-staging', 'media-delivery')
                AND (
                    app_current_role() IN ('owner', 'sync_agent')
                    OR EXISTS (
                        SELECT 1 FROM sites s
                        WHERE s.id = app_current_site_id()
                          AND s.slug = (storage.foldername(name))[1]
                    )
                )
            )
        $pol$;

        EXECUTE 'DROP POLICY IF EXISTS p_storage_media_site_insert ON storage.objects';
        EXECUTE $pol$
            CREATE POLICY p_storage_media_site_insert ON storage.objects
            FOR INSERT
            WITH CHECK (
                bucket_id IN ('media-staging', 'media-delivery')
                AND (
                    app_current_role() = 'owner'
                    OR EXISTS (
                        SELECT 1 FROM sites s
                        WHERE s.id = app_current_site_id()
                          AND s.slug = (storage.foldername(name))[1]
                    )
                )
            )
        $pol$;
    END IF;
END
$$;
