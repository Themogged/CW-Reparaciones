from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone

from website.business.exports import resolve_export_path
from website.models import BackupRecord, ExportRecord, SecurityRateLimitBucket


class Command(BaseCommand):
    help = "Elimina exportaciones vencidas, respaldos fuera de retención y buckets expirados."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Muestra cuántos elementos se eliminarían sin modificar disco ni base de datos.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        now = timezone.now()
        removed_exports = 0
        expired_exports = ExportRecord.objects.filter(expires_at__lte=now).exclude(
            status=ExportRecord.Status.EXPIRED
        )
        for export in expired_exports:
            if not dry_run:
                try:
                    resolve_export_path(export).unlink(missing_ok=True)
                except ValueError:
                    pass
                export.status = ExportRecord.Status.EXPIRED
                export.relative_path = ""
                export.save(update_fields=("status", "relative_path"))
            removed_exports += 1

        cutoff = now - timedelta(days=settings.WEBSITE_BACKUP_RETENTION_DAYS)
        backup_root = Path(settings.PRIVATE_BACKUP_ROOT).resolve()
        removed_backups = 0
        stale_backups = BackupRecord.objects.filter(
            created_at__lt=cutoff,
            status=BackupRecord.Status.READY,
        ).exclude(relative_path="")
        for backup in stale_backups:
            if not dry_run:
                raw_candidate = backup_root / backup.relative_path
                if not raw_candidate.is_symlink():
                    candidate = raw_candidate.resolve()
                    if backup_root in candidate.parents:
                        candidate.unlink(missing_ok=True)
                backup.relative_path = ""
                backup.save(update_fields=("relative_path",))
            removed_backups += 1

        expired_buckets_qs = SecurityRateLimitBucket.objects.filter(expires_at__lte=now)
        if dry_run:
            removed_buckets = expired_buckets_qs.count()
        else:
            removed_buckets, _ = expired_buckets_qs.delete()

        prefix = "Simulación" if dry_run else "Limpieza completada"
        self.stdout.write(
            self.style.SUCCESS(
                f"{prefix}: {removed_exports} exportaciones, "
                f"{removed_backups} respaldos y {removed_buckets} contadores expirados."
            )
        )
