"""CLI entrypoint for the Windows Local Media Synchronization Agent."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.config_loader import load_dotenv_file
from hybrid_storage.backup import BackupManager
from hybrid_storage.database import HybridStorageDatabase
from hybrid_storage.local_storage import LocalMediaStore
from hybrid_storage.supabase_storage import SupabaseStorageClient
from windows_sync_agent.agent import WindowsSyncAgent
from windows_sync_agent.credentials import CredentialStore, configure_agent_logging


def main(argv: Optional[List[str]] = None) -> int:
    load_dotenv_file()
    parser = argparse.ArgumentParser(description="AI Software House Windows Media Sync Agent")
    parser.add_argument("--once", action="store_true", help="Run a single synchronization poll cycle and exit")
    parser.add_argument("--interval", type=int, default=None, help="Polling interval in seconds")
    parser.add_argument("--root", type=str, default=None, help="Local media root directory (default: C:\\desi hood cars)")
    parser.add_argument("--db-path", type=str, default=None, help="Override SQLite database path")
    parser.add_argument("--agent-id", type=str, default=None, help="Override Windows sync agent ID")
    parser.add_argument("--health", action="store_true", help="Print agent health status JSON and exit")
    parser.add_argument("--backup-now", action="store_true", help="Create local media and DB backups now")
    parser.add_argument("--verify-backup", type=str, default=None, help="Verify recovery from a backup ZIP path")
    args = parser.parse_args(argv)

    creds = CredentialStore()
    db_url = creds.get("SUPABASE_DB_URL") or creds.get("DATABASE_URL") or ""
    supa_url = creds.get("SUPABASE_URL") or ""
    service_key = creds.get("SUPABASE_SERVICE_ROLE_KEY") or ""

    local_store = LocalMediaStore(root_dir=args.root)
    log_file = str(local_store.log_dir / "windows_sync_agent.log")
    local_store.log_dir.mkdir(parents=True, exist_ok=True)
    logger = configure_agent_logging(log_file=log_file)

    if args.health:
        health_path = local_store.log_dir / "agent_health.json"
        if health_path.is_file():
            print(health_path.read_text(encoding="utf-8"))
        else:
            print(
                json.dumps(
                    {
                        "agent_id": args.agent_id or "unstarted",
                        "status": "offline",
                        "local_root_exists": local_store.root_dir.exists(),
                        "storage_usage": local_store.get_storage_usage(),
                        "supabase_configured": bool(supa_url and service_key),
                        "postgres_configured": bool(db_url),
                    },
                    indent=2,
                )
            )
        return 0

    db = HybridStorageDatabase(db_path=args.db_path, database_url=db_url)
    db.apply_migrations()
    try:
        if args.backup_now:
            bm = BackupManager(db, local_store)
            media_res = bm.create_local_media_backup()
            db_res = bm.create_database_backup()
            verify_res = bm.verify_recovery(media_res["backup_zip"])
            print(json.dumps({"local_backup": media_res, "db_backup": db_res, "recovery_test": verify_res}, indent=2))
            return 0

        if args.verify_backup:
            bm = BackupManager(db, local_store)
            res = bm.verify_recovery(args.verify_backup)
            print(json.dumps(res, indent=2))
            return 0

        cloud_client = SupabaseStorageClient(supabase_url=supa_url, service_role_key=service_key)
        agent = WindowsSyncAgent(
            db=db,
            local_store=local_store,
            cloud_storage=cloud_client,
            agent_id=args.agent_id,
            poll_interval_seconds=args.interval,
            logger=logger,
        )
        if args.once:
            res = agent.poll_once()
            print(json.dumps(res, indent=2, default=str))
            return 0

        agent.run_forever()
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
