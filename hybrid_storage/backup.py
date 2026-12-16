"""Backup and recovery verification for local media and hybrid database."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from hybrid_storage.database import HybridStorageDatabase
from hybrid_storage.local_storage import LocalMediaStore
from hybrid_storage.security import PathSecurityError, ValidationError, redact_secrets
from hybrid_storage.validation import compute_sha256, safe_resolve_under_root, validate_site_slug


class BackupManager:
    """Handles local media ZIP+manifest backups, DB snapshots, rotation, and recovery verification."""

    def __init__(
        self,
        db: HybridStorageDatabase,
        local_store: LocalMediaStore,
        backup_root: Path | str | None = None,
    ) -> None:
        self.db = db
        self.local_store = local_store
        env_backup = os.environ.get("LOCAL_BACKUP_ROOT", "").strip()
        self.backup_root = Path(backup_root or env_backup or (self.local_store.root_dir / "_backups"))

    def create_local_media_backup(
        self,
        site_slug: Optional[str] = None,
        retention_keep: int = 7,
    ) -> Dict[str, Any]:
        self.backup_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        scope = validate_site_slug(site_slug) if site_slug else "all_sites"
        site_row = self.db.get_site_by_slug(scope) if site_slug else None
        zip_path = self.backup_root / f"local_media_backup_{scope}_{stamp}.zip"
        manifest_path = self.backup_root / f"local_media_backup_{scope}_{stamp}.manifest.json"

        run_id = self.db.create_backup_run(
            backup_type="local_media",
            backup_location=str(zip_path),
            site_id=site_row["id"] if site_row else None,
        )

        try:
            files_to_backup: List[tuple[str, Path]] = []
            if site_slug:
                for p in self.local_store.list_site_files(scope):
                    rel = f"{scope}/{p.name}"
                    files_to_backup.append((rel, p))
            else:
                if self.local_store.root_dir.exists():
                    for child in sorted(self.local_store.root_dir.iterdir()):
                        if not child.is_dir() or child.name.startswith("_") or child.name.startswith("."):
                            continue
                        try:
                            slug = validate_site_slug(child.name)
                        except PathSecurityError:
                            continue
                        for p in self.local_store.list_site_files(slug):
                            files_to_backup.append((f"{slug}/{p.name}", p))

            manifest_entries: List[Dict[str, Any]] = []
            total_bytes = 0
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for rel_arc, file_path in files_to_backup:
                    data = file_path.read_bytes()
                    digest = compute_sha256(data)
                    total_bytes += len(data)
                    manifest_entries.append(
                        {
                            "relative_path": rel_arc,
                            "size_bytes": len(data),
                            "sha256": digest,
                        }
                    )
                    zf.write(file_path, arcname=rel_arc)

                manifest_obj = {
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "scope": scope,
                    "file_count": len(manifest_entries),
                    "total_bytes": total_bytes,
                    "files": manifest_entries,
                }
                manifest_bytes = json.dumps(manifest_obj, indent=2).encode("utf-8")
                zf.writestr("manifest.json", manifest_bytes)

            manifest_path.write_bytes(manifest_bytes)
            manifest_sha = compute_sha256(manifest_bytes)

            self._rotate_old_backups(prefix=f"local_media_backup_{scope}_", retention_keep=retention_keep)

            self.db.complete_backup_run(
                run_id=run_id,
                status="succeeded",
                file_count=len(manifest_entries),
                total_bytes=total_bytes,
                manifest_sha256=manifest_sha,
                recovery_verified=False,
            )
            self.db.log_audit_event(
                action="backup.local_media",
                resource_type="backup_runs",
                resource_id=run_id,
                outcome="allowed",
                site_id=site_row["id"] if site_row else None,
                details={"file_count": len(manifest_entries), "total_bytes": total_bytes},
            )
            return {
                "run_id": run_id,
                "status": "succeeded",
                "backup_zip": str(zip_path),
                "manifest_path": str(manifest_path),
                "manifest_sha256": manifest_sha,
                "file_count": len(manifest_entries),
                "total_bytes": total_bytes,
            }
        except Exception as exc:
            self.db.complete_backup_run(run_id=run_id, status="failed", error_message=str(exc))
            raise

    def _rotate_old_backups(self, prefix: str, retention_keep: int) -> None:
        if retention_keep < 1 or not self.backup_root.exists():
            return
        zips = sorted(self.backup_root.glob(f"{prefix}*.zip"), key=lambda p: p.name, reverse=True)
        for old_zip in zips[retention_keep:]:
            old_zip.unlink(missing_ok=True)
            old_manifest = old_zip.with_suffix(".manifest.json")
            old_manifest.unlink(missing_ok=True)

    def create_database_backup(self, use_pg_dump: bool = False) -> Dict[str, Any]:
        self.backup_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        snapshot_path = self.backup_root / f"cloud_db_backup_{stamp}.json"
        run_id = self.db.create_backup_run(backup_type="cloud_db", backup_location=str(snapshot_path))
        try:
            pg_dump_path: Optional[str] = None
            if use_pg_dump and self.db.backend == "postgresql" and self.db.database_url:
                pg_dump_bin = shutil.which("pg_dump")
                if pg_dump_bin:
                    sql_dump = self.backup_root / f"cloud_db_pgdump_{stamp}.sql"
                    proc = subprocess.run(
                        [pg_dump_bin, "--no-owner", "--no-privileges", "-f", str(sql_dump), self.db.database_url],
                        capture_output=True,
                        text=True,
                        timeout=120,
                        check=False,
                    )
                    if proc.returncode != 0:
                        raise RuntimeError(f"pg_dump failed: {redact_secrets(proc.stderr)}")
                    pg_dump_path = str(sql_dump)

            tables = self.db.export_all_tables_snapshot()
            payload = {
                "created_at": datetime.now(timezone.utc).isoformat(),
                "backend": self.db.backend,
                "pg_dump_path": pg_dump_path,
                "tables": redact_secrets(tables),
            }
            raw = json.dumps(payload, indent=2, default=str).encode("utf-8")
            snapshot_path.write_bytes(raw)
            manifest_sha = compute_sha256(raw)
            row_count = sum(len(v) for v in tables.values())
            self.db.complete_backup_run(
                run_id=run_id,
                status="succeeded",
                file_count=row_count,
                total_bytes=len(raw),
                manifest_sha256=manifest_sha,
                recovery_verified=False,
            )
            return {
                "run_id": run_id,
                "status": "succeeded",
                "backup_file": str(snapshot_path),
                "pg_dump_file": pg_dump_path,
                "row_count": row_count,
                "total_bytes": len(raw),
                "manifest_sha256": manifest_sha,
            }
        except Exception as exc:
            self.db.complete_backup_run(run_id=run_id, status="failed", error_message=str(exc))
            raise

    def verify_recovery(
        self,
        backup_zip_path: Path | str,
        restore_target_dir: Path | str | None = None,
    ) -> Dict[str, Any]:
        """Extract backup into an isolated folder (or restore target) and verify 100% SHA-256 parity."""
        zip_file = Path(backup_zip_path)
        if not zip_file.is_file():
            raise FileNotFoundError(f"Backup archive not found: '{zip_file}'.")

        run_id = self.db.create_backup_run(
            backup_type="full_recovery_test",
            backup_location=str(zip_file),
        )
        temp_ctx: Optional[tempfile.TemporaryDirectory] = None
        try:
            if restore_target_dir is None:
                temp_ctx = tempfile.TemporaryDirectory(prefix="hybrid_recovery_verify_")
                target_root = Path(temp_ctx.name)
            else:
                target_root = Path(restore_target_dir)
                target_root.mkdir(parents=True, exist_ok=True)

            with zipfile.ZipFile(zip_file, "r") as zf:
                if "manifest.json" not in zf.namelist():
                    raise ValidationError("Backup archive is missing manifest.json.")
                manifest_bytes = zf.read("manifest.json")
                manifest = json.loads(manifest_bytes.decode("utf-8"))
                manifest_sha = compute_sha256(manifest_bytes)

                verified_count = 0
                verified_bytes = 0
                for entry in manifest.get("files", []):
                    rel_path = str(entry["relative_path"])
                    expected_sha = str(entry["sha256"]).lower()
                    expected_size = int(entry["size_bytes"])
                    dest_path = safe_resolve_under_root(target_root, rel_path)
                    dest_path.parent.mkdir(parents=True, exist_ok=True)
                    restored_bytes = zf.read(rel_path)
                    if len(restored_bytes) != expected_size:
                        raise ValidationError(
                            f"Recovery size mismatch for '{rel_path}': expected {expected_size}, got {len(restored_bytes)}."
                        )
                    actual_sha = compute_sha256(restored_bytes)
                    if actual_sha != expected_sha:
                        raise ValidationError(
                            f"Recovery SHA-256 mismatch for '{rel_path}': expected {expected_sha}, got {actual_sha}."
                        )
                    dest_path.write_bytes(restored_bytes)
                    verified_count += 1
                    verified_bytes += len(restored_bytes)

            self.db.complete_backup_run(
                run_id=run_id,
                status="verified",
                file_count=verified_count,
                total_bytes=verified_bytes,
                manifest_sha256=manifest_sha,
                recovery_verified=True,
            )
            self.db.log_audit_event(
                action="backup.verify_recovery",
                resource_type="backup_runs",
                resource_id=run_id,
                outcome="allowed",
                details={"verified_files": verified_count, "verified_bytes": verified_bytes},
            )
            return {
                "run_id": run_id,
                "status": "verified",
                "recovery_verified": True,
                "verified_files": verified_count,
                "verified_bytes": verified_bytes,
                "manifest_sha256": manifest_sha,
            }
        except Exception as exc:
            self.db.complete_backup_run(
                run_id=run_id,
                status="failed",
                recovery_verified=False,
                error_message=str(exc),
            )
            raise
        finally:
            if temp_ctx is not None:
                temp_ctx.cleanup()
