from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import sqlite3
import threading
import time
from typing import Iterator

from .config import DB_PATH, DEFAULT_SETTINGS

_thread_local = threading.local()
_ensured_dirs: set[str] = set()
_ensured_dirs_lock = threading.Lock()
_all_conns_lock = threading.Lock()
_max_cached_paths_per_thread = 4


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _ensure_parent_dir(target: Path) -> None:
    parent = str(target.parent)
    if parent in _ensured_dirs:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with _ensured_dirs_lock:
        if len(_ensured_dirs) > 64:
            _ensured_dirs.clear()
        _ensured_dirs.add(parent)


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    target = db_path or DB_PATH
    _ensure_parent_dir(target)
    conn = sqlite3.connect(str(target), timeout=10.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA temp_store = MEMORY;")
    conn.execute("PRAGMA cache_size = -16384;")
    return conn


def _get_pooled_conn(target: Path) -> sqlite3.Connection:
    key = os.path.abspath(str(target))
    pool: dict[str, sqlite3.Connection] | None = getattr(_thread_local, "conns", None)
    if pool is None:
        pool = {}
        _thread_local.conns = pool
    conn = pool.get(key)
    if conn is not None:
        try:
            # Verify the connection is still open and not pointing to a unlinked file
            if target.exists():
                return conn
        except OSError:
            pass
        pool.pop(key, None)
        try:
            conn.close()
        except Exception:
            pass
    if len(pool) >= _max_cached_paths_per_thread:
        old_key = next(iter(pool))
        old_conn = pool.pop(old_key)
        try:
            old_conn.close()
        except Exception:
            pass
    conn = _connect(target)
    pool[key] = conn
    return conn


def close_thread_conns() -> None:
    pool: dict[str, sqlite3.Connection] | None = getattr(_thread_local, "conns", None)
    if not pool:
        return
    for conn in list(pool.values()):
        try:
            conn.close()
        except Exception:
            pass
    pool.clear()


@contextmanager
def get_conn(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    target = db_path or DB_PATH
    conn = _get_pooled_conn(target)
    depth_map: dict[int, int] | None = getattr(_thread_local, "depths", None)
    if depth_map is None:
        depth_map = {}
        _thread_local.depths = depth_map
    cid = id(conn)
    depth = depth_map.get(cid, 0)
    depth_map[cid] = depth + 1
    try:
        yield conn
        if depth == 0 and conn.in_transaction:
            conn.commit()
    except Exception:
        if depth == 0 and conn.in_transaction:
            try:
                conn.rollback()
            except Exception:
                pass
        raise
    finally:
        if depth == 0:
            depth_map.pop(cid, None)
        else:
            depth_map[cid] = depth


def init_db(db_path: Path | None = None) -> None:
    with get_conn(db_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS presets (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                gpu_tier TEXT NOT NULL DEFAULT 'T4 / L4',
                comfy_args TEXT NOT NULL DEFAULT '',
                drive_strategy_default TEXT NOT NULL DEFAULT 'drive_symlink',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS preset_models (
                id TEXT PRIMARY KEY,
                preset_id TEXT NOT NULL,
                name TEXT NOT NULL,
                url TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'direct',
                repo_id TEXT NOT NULL DEFAULT '',
                repo_path TEXT NOT NULL DEFAULT '',
                model_type TEXT NOT NULL DEFAULT 'checkpoints',
                filename TEXT NOT NULL,
                storage_strategy TEXT NOT NULL DEFAULT 'drive_symlink',
                engine TEXT NOT NULL DEFAULT 'auto',
                size_hint TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                sort_order INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (preset_id) REFERENCES presets(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS preset_nodes (
                id TEXT PRIMARY KEY,
                preset_id TEXT NOT NULL,
                name TEXT NOT NULL,
                repo_url TEXT NOT NULL,
                branch TEXT NOT NULL DEFAULT '',
                enabled INTEGER NOT NULL DEFAULT 1,
                sort_order INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (preset_id) REFERENCES presets(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS instances (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                mode TEXT NOT NULL DEFAULT 'agent_tunnel',
                runtime_name TEXT NOT NULL DEFAULT '',
                agent_url TEXT NOT NULL DEFAULT '',
                agent_token TEXT NOT NULL DEFAULT '',
                jupyter_url TEXT NOT NULL DEFAULT '',
                jupyter_token TEXT NOT NULL DEFAULT '',
                preset_id TEXT DEFAULT NULL,
                comfy_url TEXT NOT NULL DEFAULT '',
                llama_url TEXT NOT NULL DEFAULT '',
                drive_root TEXT NOT NULL DEFAULT '/content/drive/MyDrive/ColabStudio',
                last_metrics_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'offline',
                last_seen_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT '',
                is_secret INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            -- Workflows, API Keys, Job Runs, Offline Gallery & Drive Cache
            CREATE TABLE IF NOT EXISTS hub_apps (
                id TEXT PRIMARY KEY,
                slug TEXT NOT NULL DEFAULT '',
                name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT '文生图',
                description TEXT NOT NULL DEFAULT '',
                gpu_tier TEXT NOT NULL DEFAULT 'T4 / L4',
                cover_asset TEXT NOT NULL DEFAULT '',
                cover_url TEXT NOT NULL DEFAULT '',
                is_builtin INTEGER NOT NULL DEFAULT 0,
                inputs_json TEXT NOT NULL DEFAULT '[]',
                outputs_json TEXT NOT NULL DEFAULT '[]',
                deps_json TEXT NOT NULL DEFAULT '{}',
                workflow_json TEXT NOT NULL DEFAULT '{}',
                prompt_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS api_keys (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                key_prefix TEXT NOT NULL,
                key_hash TEXT NOT NULL UNIQUE,
                enabled INTEGER NOT NULL DEFAULT 1,
                rate_limit_rpm INTEGER NOT NULL DEFAULT 60,
                request_count INTEGER NOT NULL DEFAULT 0,
                last_used_at TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS hub_runs (
                id TEXT PRIMARY KEY,
                app_id TEXT NOT NULL DEFAULT '',
                app_name TEXT NOT NULL DEFAULT '',
                instance_id TEXT NOT NULL DEFAULT '',
                prompt_id TEXT NOT NULL DEFAULT '',
                state TEXT NOT NULL DEFAULT 'queued',
                progress REAL NOT NULL DEFAULT 0,
                step_current INTEGER NOT NULL DEFAULT 0,
                step_total INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL DEFAULT '',
                params_json TEXT NOT NULL DEFAULT '{}',
                output_ids_json TEXT NOT NULL DEFAULT '[]',
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS hub_runs_app ON hub_runs(app_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS hub_gallery (
                id TEXT PRIMARY KEY,
                sha256 TEXT NOT NULL,
                filename TEXT NOT NULL,
                mime TEXT NOT NULL,
                kind TEXT NOT NULL DEFAULT 'image',
                bytes INTEGER NOT NULL DEFAULT 0,
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'comfy',
                app_id TEXT NOT NULL DEFAULT '',
                app_name TEXT NOT NULL DEFAULT '',
                prompt_id TEXT NOT NULL DEFAULT '',
                prompt_summary TEXT NOT NULL DEFAULT '',
                seed TEXT NOT NULL DEFAULT '',
                workflow_json TEXT NOT NULL DEFAULT '',
                prompt_json TEXT NOT NULL DEFAULT '',
                drive_file_id TEXT NOT NULL DEFAULT '',
                favorite INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS hub_gallery_created ON hub_gallery(created_at DESC);
            CREATE INDEX IF NOT EXISTS hub_gallery_sha ON hub_gallery(sha256);

            CREATE TABLE IF NOT EXISTS hub_drive_cache (
                cache_key TEXT PRIMARY KEY,
                role TEXT NOT NULL,
                env_tag TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                filename TEXT NOT NULL,
                drive_file_id TEXT NOT NULL,
                size_bytes INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
            """
        )

        # 兼容升级已有数据库
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(instances)").fetchall()}
        if "runtime_name" not in cols:
            conn.execute("ALTER TABLE instances ADD COLUMN runtime_name TEXT NOT NULL DEFAULT ''")
        if "llama_url" not in cols:
            conn.execute("ALTER TABLE instances ADD COLUMN llama_url TEXT NOT NULL DEFAULT ''")
        wf_cols = {row["name"] for row in conn.execute("PRAGMA table_info(hub_apps)").fetchall()}
        if "slug" not in wf_cols:
            conn.execute("ALTER TABLE hub_apps ADD COLUMN slug TEXT NOT NULL DEFAULT ''")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS hub_apps_slug_uniq ON hub_apps(slug) WHERE slug != ''"
        )
        run2_cols = {row["name"] for row in conn.execute("PRAGMA table_info(hub_runs)").fetchall()}
        if "webhook_url" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN webhook_url TEXT NOT NULL DEFAULT ''")
        if "source" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN source TEXT NOT NULL DEFAULT 'api'")
        if "raw_prompt_json" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN raw_prompt_json TEXT NOT NULL DEFAULT ''")
        if "idempotency_key" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN idempotency_key TEXT NOT NULL DEFAULT ''")
        if "idempotency_scope" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN idempotency_scope TEXT NOT NULL DEFAULT ''")
        if "idempotency_hash" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN idempotency_hash TEXT NOT NULL DEFAULT ''")
        if "webhook_status" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN webhook_status TEXT NOT NULL DEFAULT ''")
        if "webhook_attempts" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN webhook_attempts INTEGER NOT NULL DEFAULT 0")
        if "webhook_error" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN webhook_error TEXT NOT NULL DEFAULT ''")
        if "api_key_name" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN api_key_name TEXT NOT NULL DEFAULT ''")
        if "finished_at" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN finished_at TEXT NOT NULL DEFAULT ''")
        if "retry_of" not in run2_cols:
            conn.execute("ALTER TABLE hub_runs ADD COLUMN retry_of TEXT NOT NULL DEFAULT ''")
        conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS hub_runs_idemp_uniq
            ON hub_runs(idempotency_scope, idempotency_key)
            WHERE idempotency_key != ''
            """
        )

        ts = now_iso()
        for key, val, is_secret in DEFAULT_SETTINGS:
            conn.execute(
                """
                INSERT OR IGNORE INTO settings (key, value, is_secret, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (key, val, is_secret, ts),
            )
