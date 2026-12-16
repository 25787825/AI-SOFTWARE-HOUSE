-- Phase 6: Data Retention, Automatic Deletion Protection, and Backup Verification Helpers

CREATE OR REPLACE FUNCTION prevent_automatic_media_delete()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.auto_delete_blocked = TRUE
       AND COALESCE(current_setting('app.allow_retention_purge', true), 'false') <> 'true' THEN
        RAISE EXCEPTION 'Automatic or unapproved deletion of media_files (%) is blocked by retention policy.', OLD.id;
    END IF;
    RETURN OLD;
END;
$$;

DROP TRIGGER IF EXISTS trg_prevent_automatic_media_delete ON media_files;
CREATE TRIGGER trg_prevent_automatic_media_delete
    BEFORE DELETE ON media_files
    FOR EACH ROW
    EXECUTE FUNCTION prevent_automatic_media_delete();

CREATE OR REPLACE VIEW v_retention_eligible_records AS
SELECT
    c.id AS customer_id,
    c.site_id,
    s.slug AS site_slug,
    s.retention_days,
    c.retention_expires_at,
    c.deleted_at,
    (c.retention_expires_at IS NOT NULL AND c.retention_expires_at <= NOW()) AS retention_expired
FROM customers c
JOIN sites s ON s.id = c.site_id;
