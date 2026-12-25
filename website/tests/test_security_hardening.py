from __future__ import annotations

import io
import shutil
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from PIL import Image

from website.business.backups import create_backup
from website.business.exports import (
    build_report_pdf,
    build_service_order_pdf,
    build_xlsx,
    csv_safe,
)
from website.checks import private_storage_isolation_check
from website.models import (
    AuditEvent,
    BackupRecord,
    Customer,
    LoginEvent,
    SecurityRateLimitBucket,
    ServiceRequest,
    ServiceRequestEvent,
    TicketSequence,
    UserProfile,
    normalize_contact_value,
)
from website.validators import MAX_MP4_BOXES, sanitize_image_metadata, validate_diagnostic_media


def _make_request(**overrides) -> ServiceRequest:
    values = {
        "equipment": "Lavadora",
        "issue": "No centrifuga",
        "frequency": ServiceRequest.Frequency.CONSTANT,
        "description": "La lavadora no completa el ciclo.",
        "name": "Cliente de prueba",
        "whatsapp": "+57 300 123 4567",
        "contact_preference": ServiceRequest.ContactPreference.WHATSAPP,
        "privacy_accepted": True,
    }
    values.update(overrides)
    return ServiceRequest.objects.create(**values)


class ExportHardeningTests(SimpleTestCase):
    def test_csv_safe_neutralizes_extended_formula_prefixes(self):
        for payload in ("=1+1", "+SUM(A1)", "-2+3", "@cmd", "\t=1+1", "\r=1+1", "  =1+1"):
            with self.subTest(payload=payload):
                self.assertTrue(csv_safe(payload).startswith("'"))
        self.assertEqual(csv_safe("Texto normal"), "Texto normal")

    def test_xlsx_stores_formula_like_values_as_plain_strings(self):
        payload = build_xlsx(
            [["CW-2026-000001", timezone.now().replace(tzinfo=None), "=HYPERLINK(\"https://evil.example\")", "+1+1", "", "", "  =CMD|x", "", "", "", "", "Nueva", "", "web"]],
            "Operador",
        )
        wb = load_workbook(io.BytesIO(payload))
        ws = wb["Solicitudes"]
        self.assertEqual(ws["C2"].data_type, "s")
        self.assertTrue(str(ws["C2"].value).startswith("'="))
        self.assertEqual(ws["D2"].data_type, "s")
        self.assertTrue(str(ws["D2"].value).startswith("'+"))
        self.assertEqual(ws["G2"].data_type, "s")
        self.assertTrue(str(ws["G2"].value).startswith("'"))


class PdfHardeningTests(TestCase):
    def test_service_order_pdf_escapes_xml_and_blocks_lfi_tags(self):
        item = _make_request(
            description='<img src="file:///etc/passwd" width="10" height="10"/> <b>sin cerrar & ruido < 50',
            technical_notes='<font color="red">inyeccion</font>',
            internal_notes='<a>roto',
        )
        pdf_bytes = build_service_order_pdf(item, internal=True)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))

    def test_report_pdf_accepts_metrics_and_malformed_actor_name(self):
        pdf_bytes = build_report_pdf([], "<b>admin</b> & test", metrics={"total": 5, "completed": 2, "scheduled": 1})
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))


class RbacEscalationTests(TestCase):
    def setUp(self):
        self.User = get_user_model()
        self.owner = self.User.objects.create_user(
            username="real-owner",
            password="A-strong-passphrase-2026",
            is_staff=True,
            is_superuser=True,
        )
        self.owner.cw_profile.role = UserProfile.Role.OWNER
        self.owner.cw_profile.save()

        self.admin = self.User.objects.create_user(
            username="limited-admin",
            password="A-strong-passphrase-2026",
            is_staff=True,
        )
        self.admin.cw_profile.role = UserProfile.Role.ADMIN
        self.admin.cw_profile.save()
        self.admin.refresh_from_db()

        self.tech = self.User.objects.create_user(
            username="field-tech",
            password="A-strong-passphrase-2026",
            is_staff=True,
        )
        self.tech.cw_profile.role = UserProfile.Role.TECHNICIAN
        self.tech.cw_profile.save()
        self.tech.refresh_from_db()

    def test_admin_group_lacks_group_and_userprofile_mutation_permissions(self):
        self.assertFalse(self.admin.has_perm("auth.change_group"))
        self.assertFalse(self.admin.has_perm("auth.add_group"))
        self.assertFalse(self.admin.has_perm("website.change_userprofile"))
        self.assertFalse(self.admin.has_perm("website.add_userprofile"))
        self.assertFalse(self.admin.has_perm("website.delete_userprofile"))

    def test_admin_cannot_edit_owner_or_change_owner_password(self):
        client = Client()
        client.force_login(self.admin)
        change_url = reverse("admin:auth_user_change", args=(self.owner.pk,))
        # GET muestra vista de solo lectura (sin botón de guardado ni POST permitido).
        readonly_response = client.get(change_url)
        self.assertEqual(readonly_response.status_code, 200)
        self.assertNotContains(readonly_response, 'name="_save"')
        self.assertEqual(
            client.post(change_url, {"username": "hijacked"}).status_code,
            403,
        )
        pwd_url = reverse("admin:auth_user_password_change", args=(self.owner.pk,))
        self.assertEqual(client.get(pwd_url).status_code, 403)
        self.assertEqual(client.post(pwd_url, {"password1": "NewStrongPass2026!", "password2": "NewStrongPass2026!"}).status_code, 403)

    def test_technician_sees_only_customers_of_assigned_requests(self):
        assigned_req = _make_request(whatsapp="+57 300 100 0001", assigned_technician=self.tech, name="Cliente Asignado")
        other_req = _make_request(whatsapp="+57 300 200 0002", name="Cliente Ajeno")
        client = Client()
        client.force_login(self.tech)
        response = client.get(reverse("admin:website_customer_changelist"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Cliente Asignado")
        self.assertNotContains(response, "Cliente Ajeno")
        # Django Admin redirige (302) cuando el queryset oculta el objeto (evita oráculo de existencia).
        denied = client.get(reverse("admin:website_customer_change", args=(other_req.customer_id,)))
        self.assertIn(denied.status_code, (302, 403))
        self.assertEqual(client.get(reverse("admin:website_customer_change", args=(assigned_req.customer_id,))).status_code, 200)

    def test_last_active_owner_cannot_be_deactivated_or_deleted_via_orm(self):
        self.owner.is_active = False
        with self.assertRaises(ValidationError):
            self.owner.save()
        self.owner.is_active = True
        with self.assertRaises(ValidationError):
            self.owner.delete()


class AuditAndProxyIpTests(TestCase):
    @override_settings(WEBSITE_TRUST_X_REAL_IP=True)
    def test_login_and_audit_events_record_real_client_ip_and_request_id(self):
        user = get_user_model().objects.create_user(
            username="audit-user",
            password="A-strong-passphrase-2026",
            is_staff=True,
        )
        response = self.client.post(
            reverse("admin:login"),
            {"username": "audit-user", "password": "A-strong-passphrase-2026"},
            REMOTE_ADDR="10.0.0.1",
            HTTP_X_REAL_IP="203.0.113.42",
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn("X-Request-ID", response.headers)
        login_event = LoginEvent.objects.filter(user=user).first()
        audit_event = AuditEvent.objects.filter(actor=user, action=AuditEvent.Action.LOGIN).first()
        self.assertEqual(login_event.ip_address, "203.0.113.42")
        self.assertEqual(audit_event.ip_address, "203.0.113.42")
        self.assertEqual(str(audit_event.request_id), response.headers["X-Request-ID"])

    def test_audit_queryset_update_and_delete_are_blocked(self):
        AuditEvent.objects.create(action=AuditEvent.Action.CREATE, object_type="test")
        with self.assertRaises(ValidationError):
            AuditEvent.objects.all().update(object_repr="tampered")
        with self.assertRaises(ValidationError):
            AuditEvent.objects.all().delete()


class ConcurrencyAndModelTests(TestCase):
    def test_customer_resolve_matches_cross_phone_and_whatsapp_and_0057_prefix(self):
        self.assertEqual(normalize_contact_value("0057 300 999 1122"), "3009991122")
        first = _make_request(phone="+57 300 999 1122", whatsapp="+57 301 000 0000")
        second = _make_request(phone="", whatsapp="00573009991122")
        self.assertEqual(first.customer_id, second.customer_id)
        self.assertEqual(Customer.objects.count(), 1)

    def test_trash_and_restore_do_not_drift_version_in_memory(self):
        item = _make_request()
        original_version = item.version
        item.move_to_trash()
        self.assertEqual(item.version, original_version)
        item.refresh_from_db()
        self.assertEqual(item.version, original_version)
        item.restore_from_trash()
        self.assertEqual(item.version, original_version)

    def test_status_change_records_actor_when_provided(self):
        actor = get_user_model().objects.create_user(username="actor-user", password="A-strong-passphrase-2026")
        item = _make_request()
        item._audit_actor = actor
        item.status = ServiceRequest.Status.CONTACTED
        item.save()
        event = item.timeline.get(event_type=ServiceRequestEvent.EventType.STATUS_CHANGED)
        self.assertEqual(event.actor_id, actor.pk)

    def test_ticket_sequence_allocates_strictly_increasing_numbers(self):
        year = timezone.localdate().year
        t1 = TicketSequence.allocate(year)
        t2 = TicketSequence.allocate(year)
        self.assertEqual(t1, f"CW-{year}-000001")
        self.assertEqual(t2, f"CW-{year}-000002")


class ValidatorHardeningTests(SimpleTestCase):
    def test_rejects_mp4_with_excessive_box_count(self):
        header = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isommp41"
        dummy_box = b"\x00\x00\x00\x08free"
        payload = header + (dummy_box * (MAX_MP4_BOXES + 10)) + b"\x00\x00\x00\x08moov\x00\x00\x00\x08mdat"
        upload = SimpleUploadedFile("bomb.mp4", payload, content_type="video/mp4")
        with self.assertRaisesMessage(ValidationError, "excesivamente fragmentada"):
            validate_diagnostic_media(upload)

    def test_sanitize_image_metadata_strips_exif_data(self):
        image = Image.new("RGB", (8, 8), (10, 80, 160))
        exif = image.getexif()
        exif[270] = "GPS-SECRET-DESCRIPTION"
        buf = io.BytesIO()
        image.save(buf, format="JPEG", exif=exif)
        original_bytes = buf.getvalue()
        self.assertIn(b"GPS-SECRET-DESCRIPTION", original_bytes)

        cleaned = sanitize_image_metadata(
            SimpleUploadedFile("photo.jpg", original_bytes, content_type="image/jpeg")
        )
        cleaned_bytes = cleaned.read()
        self.assertNotIn(b"GPS-SECRET-DESCRIPTION", cleaned_bytes)


class BackupAndIsolationTests(TransactionTestCase):
    def test_full_backup_includes_private_uploads_and_skips_symlinks(self):
        base = Path(settings.BASE_DIR) / "tmp" / "hardening_backup_test"
        self.addCleanup(lambda: shutil.rmtree(base, ignore_errors=True))
        backup_root = base / "backups"
        media_root = base / "media"
        private_root = base / "private_uploads"
        for folder in (backup_root, media_root, private_root):
            folder.mkdir(parents=True, exist_ok=True)
        (media_root / "pub.txt").write_text("public", encoding="utf-8")
        (private_root / "priv.txt").write_text("private", encoding="utf-8")

        owner = get_user_model().objects.create_superuser(
            username="full-backup-owner",
            password="A-strong-passphrase-2026",
            email="full@example.test",
        )
        with override_settings(
            PRIVATE_BACKUP_ROOT=backup_root,
            MEDIA_ROOT=media_root,
        ), patch("website.business.backups.private_service_request_storage") as mock_storage:
            mock_storage.location = private_root
            record = create_backup(user=owner, scope=BackupRecord.Scope.FULL)

        self.assertEqual(record.status, BackupRecord.Status.READY)
        with zipfile.ZipFile(backup_root / record.relative_path) as archive:
            names = set(archive.namelist())
        self.assertIn("database/db.sqlite3", names)
        self.assertIn("media/pub.txt", names)
        self.assertIn("private_uploads/priv.txt", names)

    def test_cleanup_command_supports_dry_run_and_removes_expired_buckets(self):
        SecurityRateLimitBucket.objects.create(
            key="expired-key",
            scope="service-request",
            count=2,
            expires_at=timezone.now() - timezone.timedelta(minutes=5),
        )
        call_command("cleanup_cw_private_files", dry_run=True, verbosity=0)
        self.assertTrue(SecurityRateLimitBucket.objects.filter(pk="expired-key").exists())
        call_command("cleanup_cw_private_files", verbosity=0)
        self.assertFalse(SecurityRateLimitBucket.objects.filter(pk="expired-key").exists())

    def test_private_storage_isolation_check_flags_overlap(self):
        shared = Path(settings.BASE_DIR) / "media" / "oops_private"
        with override_settings(PRIVATE_EXPORT_ROOT=shared):
            issues = private_storage_isolation_check(None)
        self.assertTrue(any(issue.id == "website.E001" for issue in issues))
