from __future__ import annotations

import hashlib
import json
import logging
import secrets
from pathlib import Path
from xml.sax.saxutils import escape

from django.contrib.admin.views.decorators import staff_member_required
from django.conf import settings as django_settings
from django.core.exceptions import PermissionDenied, RequestDataTooBig, TooManyFilesSent
from django.core.mail import send_mail
from django.db.models import Prefetch, Q
from django.http import FileResponse, Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST, require_safe
from django.views.decorators.debug import sensitive_post_parameters

from .forms import ServiceRequestForm
from .models import (
    AuditEvent,
    BrandVideo,
    CustomerReview,
    CoverageZone,
    FAQItem,
    PortfolioProject,
    PortfolioVideo,
    Service,
    ServiceCategory,
    ServiceRequest,
    SiteSettings,
    ExportRecord,
    UserProfile,
)
from .business.exports import build_service_order_pdf, resolve_export_path
from .rate_limits import consume_service_request_limit, get_remote_address


ALLOWED_ATTACHMENT_CONTENT_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
}


TRACKING_FIELDS = (
    "source",
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_content",
    "utm_term",
)
logger = logging.getLogger(__name__)


def _public_projects():
    published_videos = PortfolioVideo.objects.filter(
        is_published=True,
        authorization_status=PortfolioVideo.AuthorizationStatus.AUTHORIZED,
    )
    return PortfolioProject.objects.filter(
        is_published=True,
        authorization_status=PortfolioProject.AuthorizationStatus.AUTHORIZED,
    ).select_related("service").prefetch_related(
        Prefetch("videos", queryset=published_videos, to_attr="prefetched_published_videos")
    )


def _public_zones():
    return CoverageZone.objects.filter(is_confirmed=True, is_active=True)


def _public_brand_video():
    return BrandVideo.objects.filter(
        is_published=True,
        authorization_status=BrandVideo.AuthorizationStatus.AUTHORIZED,
    ).first()


def _video_schema(request: HttpRequest, *, video, description: str, upload_date) -> str:
    schema = {
        "@context": "https://schema.org",
        "@type": "VideoObject",
        "name": video.title,
        "description": video.description or description,
        "thumbnailUrl": request.build_absolute_uri(video.poster_image.url),
        "uploadDate": upload_date.isoformat(),
        "contentUrl": request.build_absolute_uri(video.full_video.url),
    }
    if video.duration_seconds:
        schema["duration"] = f"PT{video.duration_seconds}S"
    # El texto del administrador no debe poder cerrar el elemento script.
    return (
        json.dumps(schema, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def _tracking_initial(request: HttpRequest) -> dict[str, str]:
    return {
        field: request.GET.get(field, "")[:200]
        for field in TRACKING_FIELDS
        if request.GET.get(field)
    }


def _active_services():
    return Service.objects.filter(
        is_active=True, category__is_active=True
    ).select_related("category")


def _service_whatsapp_message(service: Service) -> str:
    messages = {
        "lavadoras": "Hola, vi el servicio de lavadoras de CW Reparaciones y necesito revisar mi lavadora.",
        "neveras": "Hola, vi el servicio de neveras de CW Reparaciones y necesito revisar mi nevera.",
        "aires-acondicionados": "Hola, vi el servicio de aires acondicionados y quisiera solicitar información.",
    }
    if service.slug in messages:
        return messages[service.slug]
    if service.category and service.category.slug == "industriales":
        return "Hola, necesito consultar un servicio técnico para un equipo industrial."
    return f"Hola, vi el servicio de {service.name.lower()} de CW Reparaciones y necesito revisar mi equipo."


def _active_categories():
    return ServiceCategory.objects.filter(is_active=True).prefetch_related(
        Prefetch("services", queryset=_active_services())
    )


def _request_form(request: HttpRequest, **initial) -> ServiceRequestForm:
    values = _tracking_initial(request)
    values.update(initial)
    values.setdefault("source", "website")
    form = ServiceRequestForm(initial=values)
    if not SiteSettings.load().feature_services:
        form.fields["service"].queryset = Service.objects.none()
    return form


@require_safe
def home(request: HttpRequest) -> HttpResponse:
    settings_object = SiteSettings.load()
    if settings_object.feature_services:
        services = _active_services().filter(is_featured=True)
        if not services.exists():
            services = _active_services()
        categories = _active_categories()
    else:
        services = Service.objects.none()
        categories = ServiceCategory.objects.none()

    portfolio_projects = (
        _public_projects()
        if settings_object.feature_portfolio
        else PortfolioProject.objects.none()
    )
    customer_reviews = (
        CustomerReview.objects.filter(is_published=True, is_verified=True)
        if settings_object.feature_reviews
        else CustomerReview.objects.none()
    )
    context = {
        "services": services,
        "service_categories": categories,
        "faqs": FAQItem.objects.filter(is_active=True, service__isnull=True),
        "portfolio_projects": portfolio_projects,
        "brand_video": _public_brand_video(),
        "customer_reviews": customer_reviews,
        "coverage_zones": _public_zones(),
        "structured_coverage_zones": _public_zones().filter(
            zone_type__in=(
                CoverageZone.ZoneType.MUNICIPALITY,
                CoverageZone.ZoneType.SECTOR,
            )
        ),
        "contextual_whatsapp_url": settings_object.whatsapp_url_for(
            "Hola, vi la página de CW Reparaciones y necesito solicitar un servicio técnico."
        ),
    }
    return render(request, "website/home.html", context)


@require_safe
def service_list(request: HttpRequest) -> HttpResponse:
    settings_object = SiteSettings.load()
    services = _active_services() if settings_object.feature_services else Service.objects.none()
    categories = (
        _active_categories()
        if settings_object.feature_services
        else ServiceCategory.objects.none()
    )
    return render(
        request,
        "website/services.html",
        {
            "services": services,
            "service_categories": categories,
            "contextual_whatsapp_url": settings_object.whatsapp_url_for(
                "Hola, quisiera consultar un servicio técnico para mi equipo."
            ),
        },
    )


@require_safe
def service_detail(request: HttpRequest, slug: str) -> HttpResponse:
    if not SiteSettings.load().feature_services:
        raise Http404("El catálogo de servicios no está habilitado.")
    service = get_object_or_404(_active_services(), slug=slug)
    faqs = FAQItem.objects.filter(is_active=True).filter(
        Q(service=service) | Q(service__isnull=True)
    )
    return render(
        request,
        "website/service_detail.html",
        {
            "service": service,
            "faqs": faqs,
            "service_projects": _public_projects().filter(service=service),
            "related_services": _active_services().exclude(pk=service.pk)[:4],
            "contextual_whatsapp_url": SiteSettings.load().whatsapp_url_for(
                _service_whatsapp_message(service)
            ),
        },
    )


@require_safe
def service_category(request: HttpRequest, slug: str) -> HttpResponse:
    site_settings = SiteSettings.load()
    if not site_settings.feature_services:
        raise Http404("El catálogo de servicios no está habilitado.")
    categories = list(_active_categories())
    category = next((item for item in categories if item.slug == slug), None)
    if category is None:
        raise Http404("Categoría no encontrada.")
    return render(
        request,
        "website/service_category.html",
        {
            "category": category,
            "services": _active_services().filter(category=category),
            "service_categories": categories,
            "contextual_whatsapp_url": site_settings.whatsapp_url_for(
                "Hola, necesito consultar un servicio técnico para un equipo industrial."
                if category.slug == "industriales" else
                "Hola, quisiera consultar un servicio técnico para un equipo del hogar."
            ),
        },
    )


@require_safe
def coverage(request: HttpRequest) -> HttpResponse:
    return render(
        request,
        "website/coverage.html",
        {
            "coverage_zones": _public_zones(),
            "contextual_whatsapp_url": SiteSettings.load().whatsapp_url_for(
                "Hola, quisiera confirmar si tienen cobertura en mi zona."
            ),
        },
    )


@require_safe
def portfolio_list(request: HttpRequest) -> HttpResponse:
    projects = _public_projects() if SiteSettings.load().feature_portfolio else PortfolioProject.objects.none()
    return render(request, "website/portfolio_list.html", {"portfolio_projects": projects})


@require_safe
def portfolio_detail(request: HttpRequest, slug: str) -> HttpResponse:
    if not SiteSettings.load().feature_portfolio:
        raise Http404("El portafolio no está habilitado.")
    project = get_object_or_404(_public_projects(), slug=slug)
    published_videos = list(project.published_videos)
    video_schemas = []
    for video in published_videos:
        if not video.full_video or not video.poster_image:
            continue
        video_schemas.append(
            _video_schema(
                request,
                video=video,
                description=f"Registro técnico del caso {project.title}.",
                upload_date=video.created_at,
            )
        )
    return render(
        request,
        "website/portfolio_detail.html",
        {
            "project": project,
            "published_videos": published_videos,
            "video_schemas": video_schemas,
            "request_form": _request_form(request, service=project.service) if project.service else _request_form(request),
            "contextual_whatsapp_url": SiteSettings.load().whatsapp_url_for(
                f"Hola, estaba viendo el trabajo técnico de {project.equipment or 'un equipo'}"
                f"{f' {project.brand}' if project.brand else ''} en la página de CW Reparaciones "
                "y necesito revisar un equipo similar."
            ),
        },
    )


@require_safe
def process(request: HttpRequest) -> HttpResponse:
    return render(request, "website/process.html")


@require_safe
def about(request: HttpRequest) -> HttpResponse:
    brand_video = _public_brand_video()
    return render(
        request,
        "website/about.html",
        {
            "brand_video": brand_video,
            "brand_video_schema": (
                _video_schema(
                    request,
                    video=brand_video,
                    description="Presentación audiovisual de CW Reparaciones.",
                    upload_date=brand_video.published_at,
                )
                if brand_video and brand_video.published_at and brand_video.full_video and brand_video.poster_image
                else ""
            ),
        },
    )


@require_safe
def contact(request: HttpRequest) -> HttpResponse:
    settings_object = SiteSettings.load()
    return render(
        request,
        "website/contact.html",
        {
            "request_form": _request_form(request),
            "services": (
                _active_services()
                if settings_object.feature_services
                else Service.objects.none()
            ),
        },
    )


def request_service(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        return submit_request(request)
    if request.method not in {"GET", "HEAD"}:
        response = HttpResponse(status=405)
        response["Allow"] = "GET, HEAD, POST"
        return response
    settings_object = SiteSettings.load()
    if not settings_object.feature_diagnostic_form:
        raise Http404("El formulario de solicitudes no está habilitado.")

    initial = {}
    service_slug = request.GET.get("service", "").strip()
    if service_slug and settings_object.feature_services:
        selected_service = _active_services().filter(slug=service_slug).first()
        if selected_service:
            initial = {
                "service": selected_service,
                "equipment": selected_service.name,
            }

    return render(
        request,
        "website/request_service.html",
        {
            "request_form": _request_form(request, **initial),
            "contextual_whatsapp_url": settings_object.whatsapp_url_for(
                "Hola, estoy completando una solicitud en la página de CW Reparaciones "
                "y quisiera consultar por WhatsApp."
            ),
        },
    )


def _notify_new_request(service_request: ServiceRequest) -> None:
    if not getattr(django_settings, "WEBSITE_EMAIL_NOTIFICATIONS_ENABLED", False):
        return
    lines = [
        f"Número: {service_request.ticket_number}",
        f"Nombre: {service_request.name}",
        f"WhatsApp: {service_request.whatsapp}",
        f"Teléfono alternativo: {service_request.phone}",
        f"Equipo: {service_request.equipment}",
        f"Marca: {service_request.brand}",
        f"Municipio: {service_request.municipality}",
        f"Sector: {service_request.sector}",
        f"Problema: {service_request.issue}",
        f"Descripción: {service_request.description}",
    ]
    try:
        send_mail(
            f"Nueva solicitud CW Reparaciones — {service_request.ticket_number}",
            "\n".join(lines),
            django_settings.DEFAULT_FROM_EMAIL,
            [django_settings.WEBSITE_CONTACT_TO_EMAIL],
            fail_silently=False,
        )
    except Exception:
        logger.exception("No se pudo enviar la notificación interna de la solicitud %s", service_request.pk)


@sensitive_post_parameters()
@require_POST
def submit_request(request: HttpRequest) -> HttpResponse:
    settings_object = SiteSettings.load()
    if not settings_object.feature_diagnostic_form:
        raise Http404("El formulario de solicitudes no está habilitado.")

    rate_limit = consume_service_request_limit(request)
    if rate_limit.limited:
        response = HttpResponse(
            "Se alcanzó el límite temporal de solicitudes.",
            status=429,
            content_type="text/plain; charset=utf-8",
        )
        response["Retry-After"] = str(rate_limit.retry_after_seconds)
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response

    try:
        post_data = request.POST
        files_data = request.FILES
    except TooManyFilesSent:
        logger.warning("Solicitud rechazada por exceso de archivos adjuntos.")
        response = HttpResponse(
            "Solo se permite un archivo adjunto por solicitud.",
            status=400,
            content_type="text/plain; charset=utf-8",
        )
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response
    except RequestDataTooBig:
        logger.warning("Solicitud rechazada por superar el tamaño máximo permitido.")
        response = HttpResponse(
            "El archivo supera el tamaño máximo permitido.",
            status=413,
            content_type="text/plain; charset=utf-8",
        )
        response["Cache-Control"] = "private, no-store"
        response["X-Robots-Tag"] = "noindex, nofollow"
        return response

    # El honeypot recibe una respuesta indistinguible, pero también consume el
    # límite para impedir que se use como endpoint de carga ilimitada.
    if post_data.get("website"):
        return redirect("website:request_success")

    form = ServiceRequestForm(post_data, files_data)
    if not settings_object.feature_services:
        form.fields["service"].queryset = Service.objects.none()
    if not form.is_valid():
        return render(
            request,
            "website/request_service.html",
            {
                "request_form": form,
                "contextual_whatsapp_url": settings_object.whatsapp_url_for(
                    "Hola, estoy completando una solicitud en la página de CW Reparaciones "
                    "y quisiera consultar por WhatsApp."
                ),
            },
            status=400,
        )

    service_request = form.save(commit=False)
    if not service_request.source:
        service_request.source = "website"
    service_request.save()
    _notify_new_request(service_request)
    request.session["website_request_submitted"] = service_request.ticket_number
    return redirect("website:request_success")


@require_safe
def request_success(request: HttpRequest) -> HttpResponse:
    ticket_number = request.session.pop("website_request_submitted", None)
    response = render(
        request,
        "website/request_success.html",
        {
            "ticket_number": ticket_number,
            "contextual_whatsapp_url": SiteSettings.load().whatsapp_url_for(
                f"Hola, acabo de enviar la solicitud {ticket_number} desde la página de "
                "CW Reparaciones y quisiera continuar la conversación."
                if ticket_number else
                "Hola, quisiera continuar una consulta con CW Reparaciones por WhatsApp."
            ),
        },
    )
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["Pragma"] = "no-cache"
    return response


@require_safe
def privacy(request: HttpRequest) -> HttpResponse:
    return render(request, "website/privacy.html")


@require_safe
def terms(request: HttpRequest) -> HttpResponse:
    return render(request, "website/terms.html")


@require_safe
def robots(request: HttpRequest) -> HttpResponse:
    sitemap_url = request.build_absolute_uri(reverse("website:sitemap"))
    content = "\n".join(
        (
            "User-agent: *",
            "Disallow: /solicitudes/",
            f"Sitemap: {sitemap_url}",
            "",
        )
    )
    return HttpResponse(content, content_type="text/plain; charset=utf-8")


@require_safe
def sitemap(request: HttpRequest) -> HttpResponse:
    settings_object = SiteSettings.load()
    static_names = (
        "home",
        "process",
        "about",
        "contact",
        "privacy",
        "terms",
    )
    if settings_object.feature_services:
        static_names = (*static_names, "service_list")
    if _public_zones().exists():
        static_names = (*static_names, "coverage")
    if settings_object.feature_portfolio and _public_projects().exists():
        static_names = (*static_names, "portfolio_list")
    entries = [
        (request.build_absolute_uri(reverse(f"website:{name}")), None)
        for name in static_names
    ]
    if settings_object.feature_services:
        entries.extend(
            (
                request.build_absolute_uri(service.get_absolute_url()),
                service.updated_at.date().isoformat(),
            )
            for service in _active_services()
        )
    if settings_object.feature_portfolio:
        entries.extend(
            (request.build_absolute_uri(reverse("website:portfolio_detail", args=(project.slug,))), project.updated_at.date().isoformat())
            for project in _public_projects()
        )

    url_nodes = []
    for location, last_modified in entries:
        lastmod_node = f"<lastmod>{last_modified}</lastmod>" if last_modified else ""
        url_nodes.append(f"<url><loc>{escape(location)}</loc>{lastmod_node}</url>")
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        + "".join(url_nodes)
        + "</urlset>"
    )
    return HttpResponse(xml, content_type="application/xml; charset=utf-8")


@staff_member_required
@require_GET
def request_attachment_download(
    request: HttpRequest, request_id
) -> FileResponse:
    if not (
        request.user.has_perm("website.view_servicerequest")
        or request.user.has_perm("website.change_servicerequest")
    ):
        raise PermissionDenied

    # Una solicitud en la papelera deja de ser operativa. Exigir que esté
    # activa evita que un enlace antiguo conserve acceso al adjunto privado.
    service_request = get_object_or_404(
        ServiceRequest,
        pk=request_id,
        is_deleted=False,
    )
    profile = getattr(request.user, "cw_profile", None)
    if (
        profile
        and profile.role == UserProfile.Role.TECHNICIAN
        and service_request.assigned_technician_id != request.user.pk
    ):
        raise PermissionDenied
    if not service_request.diagnostic_media:
        raise Http404("La solicitud no tiene un archivo adjunto.")

    extension = Path(service_request.diagnostic_media.name).suffix.lower()
    content_type = ALLOWED_ATTACHMENT_CONTENT_TYPES.get(
        extension, "application/octet-stream"
    )
    try:
        file_handle = service_request.diagnostic_media.open("rb")
    except (FileNotFoundError, OSError) as exc:
        raise Http404("El archivo adjunto no está disponible.") from exc

    ip_address = get_remote_address(request)
    audit_kwargs = {
        "actor": request.user,
        "action": AuditEvent.Action.EXPORT,
        "object_type": "website.servicerequest.attachment",
        "object_id": str(service_request.pk),
        "object_repr": service_request.ticket_number or str(service_request.pk),
        "changes": {"download": "attachment", "extension": extension},
        "ip_address": None if ip_address == "unknown" else ip_address,
        "user_agent": request.META.get("HTTP_USER_AGENT", "")[:500],
    }
    request_id = getattr(request, "cw_request_id", None)
    if request_id is not None:
        audit_kwargs["request_id"] = request_id
    AuditEvent.objects.create(**audit_kwargs)

    response = FileResponse(
        file_handle,
        as_attachment=True,
        filename=f"solicitud-{service_request.pk}{extension}",
        content_type=content_type,
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["Cross-Origin-Resource-Policy"] = "same-origin"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return response


@staff_member_required
@require_GET
def export_download(request: HttpRequest, token) -> FileResponse:
    if not request.user.has_perm("website.download_exportrecord"):
        raise PermissionDenied
    export = get_object_or_404(ExportRecord, token=token)
    if not (
        request.user.is_superuser
        or export.created_by_id == request.user.pk
        or getattr(getattr(request.user, "cw_profile", None), "role", "") in {
            UserProfile.Role.OWNER,
            UserProfile.Role.ADMIN,
        }
    ):
        raise PermissionDenied
    if export.status != ExportRecord.Status.READY or export.expires_at <= timezone.now():
        if export.status == ExportRecord.Status.READY:
            export.status = ExportRecord.Status.EXPIRED
            export.save(update_fields=("status",))
        raise Http404("La exportación ya no está disponible.")
    try:
        path = resolve_export_path(export)
        file_handle = path.open("rb")
    except (ValueError, FileNotFoundError, OSError) as exc:
        raise Http404("La exportación no está disponible.") from exc
    digest = hashlib.sha256()
    for chunk in iter(lambda: file_handle.read(1024 * 1024), b""):
        digest.update(chunk)
    if not secrets.compare_digest(digest.hexdigest(), export.sha256):
        file_handle.close()
        raise Http404("La integridad del archivo no pudo verificarse.")
    file_handle.seek(0)
    ip_address = get_remote_address(request)
    audit_kwargs = {
        "actor": request.user,
        "action": AuditEvent.Action.EXPORT,
        "object_type": "website.exportrecord",
        "object_id": str(export.pk),
        "object_repr": export.original_filename[:255],
        "changes": {"download": True, "format": export.file_format},
        "ip_address": None if ip_address == "unknown" else ip_address,
        "user_agent": request.META.get("HTTP_USER_AGENT", "")[:500],
    }
    request_id = getattr(request, "cw_request_id", None)
    if request_id is not None:
        audit_kwargs["request_id"] = request_id
    AuditEvent.objects.create(**audit_kwargs)
    response = FileResponse(file_handle, as_attachment=True, filename=export.original_filename)
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["Pragma"] = "no-cache"
    response["X-Content-Type-Options"] = "nosniff"
    response["Content-Security-Policy"] = "sandbox; default-src 'none'"
    return response


@staff_member_required
@require_GET
def service_order_pdf(request: HttpRequest, request_id) -> HttpResponse:
    if not request.user.has_perm("website.view_servicerequest"):
        raise PermissionDenied
    service_request = get_object_or_404(ServiceRequest, pk=request_id, is_deleted=False)
    profile = getattr(request.user, "cw_profile", None)
    is_technician = profile and profile.role == UserProfile.Role.TECHNICIAN
    if is_technician and service_request.assigned_technician_id != request.user.pk:
        raise PermissionDenied
    internal = request.GET.get("mode") == "internal"
    if internal and not request.user.has_perm("website.change_servicerequest"):
        raise PermissionDenied
    content = build_service_order_pdf(service_request, internal=internal)
    response = HttpResponse(content, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'inline; filename="cw-reparaciones-orden-{service_request.ticket_number}.pdf"'
    )
    response["Cache-Control"] = "private, no-store, max-age=0"
    response["X-Content-Type-Options"] = "nosniff"
    return response


def error_404(request: HttpRequest, exception) -> HttpResponse:
    return render(request, "website/404.html", status=404)


def error_500(request: HttpRequest) -> HttpResponse:
    return render(request, "website/500.html", status=500)
