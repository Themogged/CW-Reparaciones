from __future__ import annotations

from django import template
from django.db import connection
from django.db.models import Count, Q
from django.utils import timezone

from website.models import BackupRecord, Customer, ExportRecord, ServiceRequest, UserProfile


register = template.Library()


@register.simple_tag(takes_context=True)
def cw_dashboard(context):
    request = context["request"]
    user = request.user
    requests = ServiceRequest.objects.filter(is_deleted=False)
    profile = getattr(user, "cw_profile", None)
    if profile and profile.role == UserProfile.Role.TECHNICIAN:
        requests = requests.filter(assigned_technician=user)

    today = timezone.localdate()
    month_start = today.replace(day=1)
    can_view_requests = user.has_perm("website.view_servicerequest")
    can_view_customers = user.has_perm("website.view_customer")
    can_view_backups = user.has_perm("website.view_backuprecord")
    can_download_exports = user.has_perm("website.download_exportrecord")

    active_filter = ~Q(status__in=(ServiceRequest.Status.COMPLETED, ServiceRequest.Status.CANCELLED))
    if can_view_requests:
        metrics = requests.aggregate(
            total=Count("pk"),
            new=Count("pk", filter=Q(status=ServiceRequest.Status.NEW)),
            active=Count("pk", filter=active_filter),
            completed_month=Count(
                "pk",
                filter=Q(
                    status=ServiceRequest.Status.COMPLETED,
                    completed_at__date__gte=month_start,
                ),
            ),
            scheduled=Count("pk", filter=Q(status=ServiceRequest.Status.SCHEDULED)),
            unassigned=Count("pk", filter=active_filter & Q(assigned_technician__isnull=True)),
        )
        recent = list(requests.select_related("service", "assigned_technician")[:8])
    else:
        metrics = {
            "total": 0,
            "new": 0,
            "active": 0,
            "completed_month": 0,
            "scheduled": 0,
            "unassigned": 0,
        }
        recent = []

    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        database_status = "Operativa"
        database_ok = True
    except Exception:
        database_status = "Requiere revisión"
        database_ok = False

    if can_view_customers:
        customers_qs = Customer.objects.filter(is_deleted=False)
        if profile and profile.role == UserProfile.Role.TECHNICIAN:
            customers_qs = customers_qs.filter(service_requests__assigned_technician=user).distinct()
        customers_count = customers_qs.count()
    else:
        customers_count = None

    latest_backup = (
        BackupRecord.objects.filter(status=BackupRecord.Status.READY).first()
        if can_view_backups
        else None
    )
    exports_ready = (
        ExportRecord.objects.filter(
            created_by=user,
            status=ExportRecord.Status.READY,
            expires_at__gt=timezone.now(),
        ).count()
        if can_download_exports
        else None
    )

    notifications = []
    if can_view_requests and metrics["new"]:
        notifications.append(f"{metrics['new']} solicitud(es) nueva(s) requieren revisión.")
    if can_view_requests and metrics["unassigned"]:
        notifications.append(f"{metrics['unassigned']} solicitud(es) activa(s) aún no tienen técnico.")

    return {
        "total": metrics["total"],
        "new": metrics["new"],
        "active": metrics["active"],
        "completed_month": metrics["completed_month"],
        "scheduled": metrics["scheduled"],
        "unassigned": metrics["unassigned"],
        "customers": customers_count,
        "recent": recent,
        "notifications": notifications,
        "database_status": database_status,
        "database_ok": database_ok,
        "latest_backup": latest_backup,
        "exports_ready": exports_ready,
        "can_view_backups": can_view_backups,
    }
