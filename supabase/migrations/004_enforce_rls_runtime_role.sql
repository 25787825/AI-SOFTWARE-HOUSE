-- Phase 4: Enforce PostgreSQL Row Level Security via a dedicated NOSUPERUSER NOBYPASSRLS role.
-- PostgreSQL SUPERUSER and BYPASSRLS roles always bypass RLS even with FORCE ROW LEVEL SECURITY.
-- Switching transactions to hybrid_rls_user guarantees real PostgreSQL RLS enforcement on all queries.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hybrid_rls_user') THEN
        CREATE ROLE hybrid_rls_user
            NOLOGIN
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOINHERIT
            NOBYPASSRLS;
    ELSE
        ALTER ROLE hybrid_rls_user
            NOSUPERUSER
            NOCREATEDB
            NOCREATEROLE
            NOINHERIT
            NOBYPASSRLS;
    END IF;
EXCEPTION WHEN insufficient_privilege THEN
    RAISE NOTICE 'Skipping role creation/alteration for hybrid_rls_user due to insufficient_privilege.';
END
$$;

DO $$
DECLARE
    target_role TEXT;
BEGIN
    FOREACH target_role IN ARRAY ARRAY['hybrid_rls_user', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = target_role) THEN
            EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', target_role);
            EXECUTE format(
                'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE '
                'sites, user_profiles, customers, media_files, media_sync_jobs, '
                'upload_logs, user_permissions, audit_logs, sync_agent_heartbeats, backup_runs '
                'TO %I',
                target_role
            );
            EXECUTE format('GRANT SELECT ON v_retention_eligible_records TO %I', target_role);
            EXECUTE format(
                'GRANT EXECUTE ON FUNCTION '
                'app_jwt_claims(), app_current_auth_uid(), app_current_site_id(), '
                'app_current_role(), app_current_profile_id(), app_is_mfa_verified(), '
                'app_has_permission(UUID, TEXT), set_updated_at_timestamp(), prevent_automatic_media_delete() '
                'TO %I',
                target_role
            );
        END IF;
    END LOOP;
END
$$;
