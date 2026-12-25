from __future__ import annotations

import os
import secrets
import shutil
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from website.business.backups import _sha256, create_backup
from website.models import AuditEvent, BackupRecord


class Command(BaseCommand):
    help = "Restaura un respaldo SQLite con confirmación literal y respaldo previo automático."

    def add_arguments(self, parser):
        parser.add_argument("backup_id")
        parser.add_argument("--user", required=True)
        parser.add_argument("--confirm", required=True, help="Debe ser RESTAURAR-CW.")

    def handle(self, *args, **options):
        if options["confirm"] != "RESTAURAR-CW":
            raise CommandError("Confirmación inválida. Usa --confirm RESTAURAR-CW.")
        if connection.vendor != "sqlite":
            raise CommandError("La restauración integrada solo admite SQLite.")
        try:
            user = get_user_model().objects.get(username=options["user"], is_active=True)
            backup = BackupRecord.objects.get(
                pk=options["backup_id"],
                scope=BackupRecord.Scope.DATABASE,
                status=BackupRecord.Status.READY,
            )
        except (get_user_model().DoesNotExist, BackupRecord.DoesNotExist) as exc:
            raise CommandError("Usuario o respaldo válido no encontrado.") from exc
        if not (user.is_superuser or user.has_perm("website.restore_backuprecord")):
            raise CommandError("El usuario no tiene permiso para restaurar respaldos.")

        root = Path(settings.PRIVATE_BACKUP_ROOT).resolve()
        if not backup.relative_path:
            raise CommandError("Ruta de respaldo inválida o archivo ausente.")
        raw_source = root / backup.relative_path
        if raw_source.is_symlink():
            raise CommandError("Ruta de respaldo inválida o archivo ausente.")
        source = raw_source.resolve()
        if root not in source.parents or not source.is_file():
            raise CommandError("Ruta de respaldo inválida o archivo ausente.")
        digest = _sha256(source)
        if not secrets.compare_digest(digest, backup.sha256):
            raise CommandError("El hash del respaldo no coincide. Restauración cancelada.")

        raw_db_path = Path(settings.DATABASES["default"]["NAME"])
        if raw_db_path.is_symlink():
            raise CommandError("La ruta de la base de datos no puede ser un enlace simbólico.")
        database_path = raw_db_path.resolve()
        if not database_path.parent.is_dir():
            raise CommandError("El directorio de la base de datos configurada no existe.")

        safety_copy = create_backup(user=user, scope=BackupRecord.Scope.DATABASE)
        temp_restore = database_path.with_name(f".{database_path.name}.restore.tmp")
        try:
            shutil.copy2(source, temp_restore)
            try:
                os.chmod(temp_restore, 0o600)
            except OSError:
                pass
            connection.close()
            os.replace(temp_restore, database_path)
            for suffix in ("-wal", "-shm"):
                sidecar = database_path.with_name(f"{database_path.name}{suffix}")
                sidecar.unlink(missing_ok=True)
        except Exception:
            temp_restore.unlink(missing_ok=True)
            raise

        AuditEvent.objects.create(
            actor=user,
            action=AuditEvent.Action.RESTORE,
            object_type="website.backuprecord",
            object_id=str(backup.pk),
            object_repr=backup.relative_path[-255:],
            changes={"safety_backup_id": str(safety_copy.pk), "sha256": backup.sha256},
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Restauración completada. Respaldo de seguridad previo: {safety_copy.pk}."
            )
        )
