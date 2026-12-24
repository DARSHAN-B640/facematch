"""
Database abstraction supporting MongoDB (Motor async driver) with a fast
SQLite WAL-mode local fallback when MongoDB is unavailable.
"""

import asyncio
import json
import logging
import sqlite3
import uuid
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorClient

from config import get_settings

logger = logging.getLogger(__name__)


def utc_now() -> datetime:
    """Return timezone-naive UTC datetime compatible with MongoDB."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _json_default(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return {"__datetime__": obj.isoformat()}
    if isinstance(obj, ObjectId):
        return str(obj)
    raise TypeError(f"Object of type {type(obj)} is not JSON serializable")


def _json_object_hook(obj: dict[str, Any]) -> Any:
    if "__datetime__" in obj:
        return datetime.fromisoformat(obj["__datetime__"])
    return obj


def _match_filter(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    """Evaluate a subset of MongoDB query operators against a document."""
    for key, expected in query.items():
        val = doc.get(key)
        if key == "_id":
            val = str(val)
            if isinstance(expected, dict) and "$in" in expected:
                if val not in [str(x) for x in expected["$in"]]:
                    return False
                continue
            if val != str(expected):
                return False
            continue

        if isinstance(expected, dict):
            for op, target in expected.items():
                if op == "$lt" and not (val is not None and val < target):
                    return False
                elif op == "$lte" and not (val is not None and val <= target):
                    return False
                elif op == "$gt" and not (val is not None and val > target):
                    return False
                elif op == "$gte" and not (val is not None and val >= target):
                    return False
                elif op == "$in" and val not in target:
                    return False
                elif op == "$ne" and val == target:
                    return False
        else:
            if isinstance(val, ObjectId):
                val = str(val)
            if isinstance(expected, ObjectId):
                expected = str(expected)
            if val != expected:
                return False
    return True


def _apply_projection(doc: dict[str, Any], projection: Optional[dict[str, int]]) -> dict[str, Any]:
    """Apply simple MongoDB inclusion projection."""
    if not projection:
        return doc
    include_keys = {k for k, v in projection.items() if v}
    if "_id" not in projection or projection.get("_id", 1):
        include_keys.add("_id")
    return {k: v for k, v in doc.items() if k in include_keys}


class LocalCursor:
    """Async cursor mimicking Motor's cursor interface."""

    def __init__(
        self,
        collection: "LocalSqliteCollection",
        query: dict[str, Any],
        projection: Optional[dict[str, int]],
    ) -> None:
        self._collection = collection
        self._query = query
        self._projection = projection
        self._sort_key: Optional[str] = None
        self._sort_dir: int = 1

    def sort(self, key: str, direction: int = 1) -> "LocalCursor":
        self._sort_key = key
        self._sort_dir = direction
        return self

    async def to_list(self, length: Optional[int] = None) -> list[dict[str, Any]]:
        docs = await asyncio.to_thread(
            self._collection._find_sync,
            self._query,
            self._projection,
            self._sort_key,
            self._sort_dir,
            length,
        )
        return docs


class LocalInsertOneResult:
    def __init__(self, inserted_id: str) -> None:
        self.inserted_id = inserted_id


class LocalInsertManyResult:
    def __init__(self, inserted_ids: list[str]) -> None:
        self.inserted_ids = inserted_ids


class LocalDeleteResult:
    def __init__(self, deleted_count: int) -> None:
        self.deleted_count = deleted_count


class LocalUpdateResult:
    def __init__(self, matched_count: int, modified_count: int) -> None:
        self.matched_count = matched_count
        self.modified_count = modified_count


class LocalSqliteCollection:
    """Fast WAL-mode SQLite collection mirroring Motor's async collection API."""

    def __init__(self, db: "LocalSqliteDatabase", name: str) -> None:
        self._db = db
        self._name = name

    def _find_sync(
        self,
        query: dict[str, Any],
        projection: Optional[dict[str, int]],
        sort_key: Optional[str],
        sort_dir: int,
        limit: Optional[int],
    ) -> list[dict[str, Any]]:
        with self._db.lock:
            # Fast indexed SQL lookup for _id, folder_id, or session_token equality
            if list(query.keys()) == ["_id"] and not isinstance(query["_id"], dict):
                rows = self._db.conn.execute(
                    f"SELECT doc_json FROM {self._name} WHERE id = ?",
                    (str(query["_id"]),),
                ).fetchall()
            elif list(query.keys()) == ["folder_id"] and not isinstance(query["folder_id"], dict):
                rows = self._db.conn.execute(
                    f"SELECT doc_json FROM {self._name} WHERE folder_id = ?",
                    (str(query["folder_id"]),),
                ).fetchall()
            else:
                rows = self._db.conn.execute(
                    f"SELECT doc_json FROM {self._name}"
                ).fetchall()

        matched: list[dict[str, Any]] = []
        for (raw_json,) in rows:
            doc = json.loads(raw_json, object_hook=_json_object_hook)
            if _match_filter(doc, query):
                matched.append(_apply_projection(doc, projection))

        if sort_key:
            matched.sort(key=lambda d: d.get(sort_key) or "", reverse=(sort_dir < 0))
        if limit is not None:
            return matched[:limit]
        return matched

    async def insert_one(self, doc: dict[str, Any]) -> LocalInsertOneResult:
        item = deepcopy(doc)
        doc_id = str(item.setdefault("_id", uuid.uuid4().hex[:24]))
        folder_id = str(item.get("folder_id", ""))
        payload = json.dumps(item, default=_json_default)

        def _write():
            with self._db.lock:
                self._db.conn.execute(
                    f"INSERT OR REPLACE INTO {self._name} (id, folder_id, doc_json) VALUES (?, ?, ?)",
                    (doc_id, folder_id, payload),
                )
                self._db.conn.commit()

        await asyncio.to_thread(_write)
        self._db.bump_version(self._name)
        return LocalInsertOneResult(doc_id)

    async def insert_many(self, docs: list[dict[str, Any]]) -> LocalInsertManyResult:
        if not docs:
            return LocalInsertManyResult([])

        rows: list[tuple[str, str, str]] = []
        ids: list[str] = []
        for doc in docs:
            item = deepcopy(doc)
            doc_id = str(item.setdefault("_id", uuid.uuid4().hex[:24]))
            folder_id = str(item.get("folder_id", ""))
            ids.append(doc_id)
            rows.append((doc_id, folder_id, json.dumps(item, default=_json_default)))

        def _write():
            with self._db.lock:
                self._db.conn.executemany(
                    f"INSERT OR REPLACE INTO {self._name} (id, folder_id, doc_json) VALUES (?, ?, ?)",
                    rows,
                )
                self._db.conn.commit()

        await asyncio.to_thread(_write)
        self._db.bump_version(self._name)
        return LocalInsertManyResult(ids)

    async def find_one(
        self, query: dict[str, Any], projection: Optional[dict[str, int]] = None
    ) -> Optional[dict[str, Any]]:
        results = await asyncio.to_thread(self._find_sync, query, projection, None, 1, 1)
        return results[0] if results else None

    def find(
        self, query: Optional[dict[str, Any]] = None, projection: Optional[dict[str, int]] = None
    ) -> LocalCursor:
        return LocalCursor(self, query or {}, projection)

    async def update_one(self, query: dict[str, Any], update: dict[str, Any]) -> LocalUpdateResult:
        def _update() -> int:
            with self._db.lock:
                if list(query.keys()) == ["_id"] and not isinstance(query["_id"], dict):
                    rows = self._db.conn.execute(
                        f"SELECT id, folder_id, doc_json FROM {self._name} WHERE id = ?",
                        (str(query["_id"]),),
                    ).fetchall()
                else:
                    rows = self._db.conn.execute(
                        f"SELECT id, folder_id, doc_json FROM {self._name}"
                    ).fetchall()

                for row_id, folder_id, raw_json in rows:
                    doc = json.loads(raw_json, object_hook=_json_object_hook)
                    if _match_filter(doc, query):
                        if "$set" in update:
                            for k, v in update["$set"].items():
                                doc[k] = deepcopy(v)
                        if "$inc" in update:
                            for k, v in update["$inc"].items():
                                doc[k] = (doc.get(k) or 0) + v
                        new_folder_id = str(doc.get("folder_id", folder_id))
                        self._db.conn.execute(
                            f"UPDATE {self._name} SET folder_id = ?, doc_json = ? WHERE id = ?",
                            (new_folder_id, json.dumps(doc, default=_json_default), row_id),
                        )
                        self._db.conn.commit()
                        return 1
            return 0

        modified = await asyncio.to_thread(_update)
        if modified:
            self._db.bump_version(self._name)
        return LocalUpdateResult(modified, modified)

    async def delete_one(self, query: dict[str, Any]) -> LocalDeleteResult:
        def _delete() -> int:
            with self._db.lock:
                if list(query.keys()) == ["_id"] and not isinstance(query["_id"], dict):
                    cur = self._db.conn.execute(
                        f"DELETE FROM {self._name} WHERE id = ?",
                        (str(query["_id"]),),
                    )
                    self._db.conn.commit()
                    return cur.rowcount

                rows = self._db.conn.execute(
                    f"SELECT id, doc_json FROM {self._name}"
                ).fetchall()
                for row_id, raw_json in rows:
                    doc = json.loads(raw_json, object_hook=_json_object_hook)
                    if _match_filter(doc, query):
                        self._db.conn.execute(
                            f"DELETE FROM {self._name} WHERE id = ?", (row_id,)
                        )
                        self._db.conn.commit()
                        return 1
            return 0

        deleted = await asyncio.to_thread(_delete)
        if deleted:
            self._db.bump_version(self._name)
        return LocalDeleteResult(deleted)

    async def delete_many(self, query: dict[str, Any]) -> LocalDeleteResult:
        def _delete() -> int:
            with self._db.lock:
                if not query:
                    cur = self._db.conn.execute(f"DELETE FROM {self._name}")
                    self._db.conn.commit()
                    return cur.rowcount

                if list(query.keys()) == ["folder_id"] and not isinstance(query["folder_id"], dict):
                    cur = self._db.conn.execute(
                        f"DELETE FROM {self._name} WHERE folder_id = ?",
                        (str(query["folder_id"]),),
                    )
                    self._db.conn.commit()
                    return cur.rowcount

                rows = self._db.conn.execute(
                    f"SELECT id, doc_json FROM {self._name}"
                ).fetchall()
                to_delete = [
                    (row_id,)
                    for row_id, raw_json in rows
                    if _match_filter(json.loads(raw_json, object_hook=_json_object_hook), query)
                ]
                if to_delete:
                    self._db.conn.executemany(
                        f"DELETE FROM {self._name} WHERE id = ?", to_delete
                    )
                    self._db.conn.commit()
                return len(to_delete)

        deleted = await asyncio.to_thread(_delete)
        if deleted:
            self._db.bump_version(self._name)
        return LocalDeleteResult(deleted)

    async def count_documents(self, query: Optional[dict[str, Any]] = None) -> int:
        query = query or {}
        if not query:
            def _count_all() -> int:
                with self._db.lock:
                    row = self._db.conn.execute(
                        f"SELECT COUNT(*) FROM {self._name}"
                    ).fetchone()
                    return int(row[0]) if row else 0

            return await asyncio.to_thread(_count_all)

        docs = await asyncio.to_thread(self._find_sync, query, {"_id": 1}, None, 1, None)
        return len(docs)


class LocalSqliteDatabase:
    """Persistent WAL-mode SQLite database mirroring Motor's database attributes."""

    COLLECTIONS = (
        "events",
        "indexed_folders",
        "face_embeddings",
        "no_face_photos",
        "scan_sessions",
        "admin_sessions",
        "audit_logs",
    )

    def __init__(self, json_or_db_path: Path) -> None:
        self.db_path = (
            json_or_db_path
            if json_or_db_path.suffix == ".db"
            else json_or_db_path.with_suffix(".db")
        )
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        import threading

        self.lock = threading.Lock()
        self.versions: dict[str, int] = {name: 0 for name in self.COLLECTIONS}
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        for name in self.COLLECTIONS:
            self.conn.execute(
                f"CREATE TABLE IF NOT EXISTS {name} ("
                "id TEXT PRIMARY KEY, "
                "folder_id TEXT DEFAULT '', "
                "doc_json TEXT NOT NULL)"
            )
            self.conn.execute(
                f"CREATE INDEX IF NOT EXISTS idx_{name}_folder ON {name} (folder_id)"
            )
        self.conn.commit()
        self._maybe_migrate_legacy_json(json_or_db_path)

    def bump_version(self, collection_name: str) -> None:
        self.versions[collection_name] = self.versions.get(collection_name, 0) + 1

    def _maybe_migrate_legacy_json(self, legacy_json_path: Path) -> None:
        """One-time migration from legacy facematch_db.json if SQLite DB is empty."""
        if legacy_json_path == self.db_path or not legacy_json_path.exists():
            return
        cur = self.conn.execute("SELECT COUNT(*) FROM indexed_folders").fetchone()
        if cur and cur[0] > 0:
            return
        try:
            loaded = json.loads(
                legacy_json_path.read_text(encoding="utf-8"),
                object_hook=_json_object_hook,
            )
            if not isinstance(loaded, dict):
                return
            for name in self.COLLECTIONS:
                docs = loaded.get(name, [])
                if not docs:
                    continue
                rows = []
                for doc in docs:
                    doc_id = str(doc.setdefault("_id", uuid.uuid4().hex[:24]))
                    folder_id = str(doc.get("folder_id", ""))
                    rows.append((doc_id, folder_id, json.dumps(doc, default=_json_default)))
                self.conn.executemany(
                    f"INSERT OR IGNORE INTO {name} (id, folder_id, doc_json) VALUES (?, ?, ?)",
                    rows,
                )
            self.conn.commit()
            logger.info("Migrated legacy JSON database into %s", self.db_path)
        except Exception as exc:
            logger.warning("Could not migrate legacy JSON DB: %s", exc)

    def close(self) -> None:
        with self.lock:
            self.conn.close()

    def __getitem__(self, name: str) -> LocalSqliteCollection:
        return LocalSqliteCollection(self, name)

    @property
    def events(self) -> LocalSqliteCollection:
        return LocalSqliteCollection(self, "events")

    @property
    def indexed_folders(self) -> LocalSqliteCollection:
        return LocalSqliteCollection(self, "indexed_folders")

    @property
    def face_embeddings(self) -> LocalSqliteCollection:
        return LocalSqliteCollection(self, "face_embeddings")

    @property
    def no_face_photos(self) -> LocalSqliteCollection:
        return LocalSqliteCollection(self, "no_face_photos")

    @property
    def scan_sessions(self) -> LocalSqliteCollection:
        return LocalSqliteCollection(self, "scan_sessions")

    @property
    def admin_sessions(self) -> LocalSqliteCollection:
        return LocalSqliteCollection(self, "admin_sessions")

    @property
    def audit_logs(self) -> LocalSqliteCollection:
        return LocalSqliteCollection(self, "audit_logs")


class DatabaseManager:
    """Manages active database connection (MongoDB or SQLite WAL local fallback)."""

    def __init__(self) -> None:
        self.client: Optional[AsyncIOMotorClient] = None
        self.db: Any = None
        self.backend_type: str = "uninitialized"

    async def connect(self) -> Any:
        settings = get_settings()
        if settings.use_local_db == "true":
            self.db = LocalSqliteDatabase(settings.local_db_path)
            self.backend_type = "local_sqlite"
            logger.info("Using local SQLite database at %s", self.db.db_path)
            return self.db

        try:
            client = AsyncIOMotorClient(
                settings.mongodb_uri,
                serverSelectionTimeoutMS=2000,
                connectTimeoutMS=2000,
            )
            await client.admin.command("ping")
            self.client = client
            self.db = client[settings.database_name]
            self.backend_type = "mongodb"
            await self._ensure_indexes()
            logger.info("Connected to MongoDB database '%s'", settings.database_name)
            return self.db
        except Exception as exc:
            if settings.use_local_db == "false":
                raise RuntimeError(f"Failed to connect to MongoDB: {exc}") from exc
            logger.warning(
                "MongoDB unreachable (%s); falling back to local SQLite DB",
                exc,
            )
            self.db = LocalSqliteDatabase(settings.local_db_path)
            self.backend_type = "local_sqlite"
            return self.db

    async def _ensure_indexes(self) -> None:
        if self.backend_type != "mongodb":
            return
        try:
            await self.db.scan_sessions.create_index("created_at", expireAfterSeconds=86400)
            await self.db.scan_sessions.create_index("session_token", unique=True)
            await self.db.admin_sessions.create_index("expires_at", expireAfterSeconds=0)
            await self.db.face_embeddings.create_index("folder_id")
        except Exception as exc:
            logger.warning("Could not ensure MongoDB indexes: %s", exc)

    async def cleanup_expired_sessions(self) -> None:
        """Delete scan sessions older than 24h and expired admin sessions."""
        if self.db is None:
            return
        from datetime import timedelta

        cutoff = utc_now() - timedelta(hours=24)
        await self.db.scan_sessions.delete_many({"created_at": {"$lt": cutoff}})
        await self.db.admin_sessions.delete_many({"expires_at": {"$lt": utc_now()}})

    async def close(self) -> None:
        if self.client is not None:
            self.client.close()
            self.client = None
        if isinstance(self.db, LocalSqliteDatabase):
            self.db.close()
            self.db = None


db_manager = DatabaseManager()


def to_object_id(value: str) -> Any:
    """Convert hex string to ObjectId if valid, otherwise return string as-is."""
    if db_manager.backend_type == "mongodb" and ObjectId.is_valid(value):
        return ObjectId(value)
    return value
