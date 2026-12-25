from __future__ import annotations

import hashlib
import os
import sqlite3
import zipfile
from pathlib import Path

from django.conf import settings
from django.db import connection
from django.utils import timezone

from website.models import AuditEvent, BackupRecord
from website.storage import private_service_request_storage


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file_handle:
        for chunk in iter(lambda: file_handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _archive_directory(archive: zipfile.ZipFile, source_root: Path, prefix: str) -> None:
    if not source_root.exists():
        return
    resolved_root = source_root.resolve()
    for path in source_root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        resolved = path.resolve()
        if resolved_root not in resolved.parents:
            continue
        archive.write(resolved, Path(prefix) / path.relative_to(source_root))


def create_backup(
    *,
    user,
    scope: str = BackupRecord.Scope.DATABASE,
    ip_address: str | None = None,
    user_agent: str = "",
    request_id=None,
) -> BackupRecord:
    if scope not in BackupRecord.Scope.values:
        raise ValueError("Alcance de respaldo no permitido.")
    record = BackupRecord.objects.create(created_by=user, scope=scope)
    root = Path(settings.PRIVATE_BACKUP_ROOT).resolve()
    stamp = timezone.localtime().strftime("%Y%m%d-%H%M%S")
    extension = ".sqlite3" if scope == BackupRecord.Scope.DATABASE else ".zip"
    relative = Path(timezone.localdate().isoformat()) / f"cw-backup-{scope}-{stamp}-{record.pk}{extension}"
    target = (root / relative).resolve()
    if root not in target.parents:
        raise ValueError("Ruta de respaldo no segura.")
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = target.with_suffix(target.suffix + ".tmp")
    database_copy: Path | None = None
    try:
        if scope in (BackupRecord.Scope.DATABASE, BackupRecord.Scope.FULL):
            connection.ensure_connection()
            if connection.vendor != "sqlite":
                raise RuntimeError("Este respaldo integrado está limitado a SQLite.")

        if scope == BackupRecord.Scope.DATABASE:
            destination = sqlite3.connect(temporary)
            try:
                connection.connection.backup(destination)
            finally:
                destination.close()
        else:
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                if scope == BackupRecord.Scope.FULL:
                    database_copy = target.parent / f"{record.pk}-database.sqlite3.tmp"
                    destination = sqlite3.connect(database_copy)
                    try:
                        connection.connection.backup(destination)
                    finally:
                        destination.close()
                    archive.write(database_copy, "database/db.sqlite3")
                _archive_directory(archive, Path(settings.MEDIA_ROOT), "media")
                private_uploads = Path(private_service_request_storage.location)
                _archive_directory(archive, private_uploads, "private_uploads")
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        temporary.replace(target)
        record.status = BackupRecord.Status.READY
        record.relative_path = relative.as_posix()
        record.size_bytes = target.stat().st_size
        record.sha256 = _sha256(target)
        record.save(update_fields=("status", "relative_path", "size_bytes", "sha256"))
        audit_kwargs = {
            "actor": user,
            "action": AuditEvent.Action.BACKUP,
            "object_type": "website.backuprecord",
            "object_id": str(record.pk),
            "object_repr": relative.name,
            "changes": {"scope": scope, "size_bytes": record.size_bytes},
            "ip_address": ip_address,
            "user_agent": (user_agent or "")[:500],
        }
        if request_id is not None:
            audit_kwargs["request_id"] = request_id
        AuditEvent.objects.create(**audit_kwargs)
        return record
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        record.status = BackupRecord.Status.FAILED
        record.error_message = str(exc)[:500]
        record.save(update_fields=("status", "error_message"))
        raise
    finally:
        if database_copy is not None:
            database_copy.unlink(missing_ok=True)
