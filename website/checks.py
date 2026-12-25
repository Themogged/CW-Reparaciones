from pathlib import Path

from django.conf import settings
from django.core.checks import Error, Tags, Warning, register

from .storage import private_service_request_storage


@register(Tags.security, deploy=True)
def pythonanywhere_proxy_check(app_configs, **kwargs):
    del app_configs, kwargs
    is_pythonanywhere = any(
        host == ".pythonanywhere.com" or host.endswith(".pythonanywhere.com")
        for host in settings.ALLOWED_HOSTS
    )
    if not settings.DEBUG and is_pythonanywhere and not settings.WEBSITE_TRUST_X_REAL_IP:
        return [
            Warning(
                "PythonAnywhere requiere confiar explícitamente en X-Real-IP para "
                "aplicar límites por visitante.",
                hint="Defina DJANGO_TRUST_X_REAL_IP=true en el entorno WSGI.",
                id="website.W001",
            )
        ]
    return []


@register(Tags.security, deploy=True)
def private_storage_isolation_check(app_configs, **kwargs):
    del app_configs, kwargs
    issues = []
    public_roots = [
        ("MEDIA_ROOT", Path(settings.MEDIA_ROOT).resolve()),
        ("STATIC_ROOT", Path(settings.STATIC_ROOT).resolve()),
    ]
    private_roots = [
        ("PRIVATE_EXPORT_ROOT", Path(settings.PRIVATE_EXPORT_ROOT).resolve()),
        ("PRIVATE_BACKUP_ROOT", Path(settings.PRIVATE_BACKUP_ROOT).resolve()),
        ("WEBSITE_PRIVATE_MEDIA_ROOT", Path(private_service_request_storage.location).resolve()),
    ]
    for priv_name, priv_path in private_roots:
        for pub_name, pub_path in public_roots:
            if priv_path == pub_path or pub_path in priv_path.parents or priv_path in pub_path.parents:
                issues.append(
                    Error(
                        f"{priv_name} no debe superponerse con {pub_name}.",
                        hint=f"Separa {priv_name} ({priv_path}) fuera de {pub_name} ({pub_path}).",
                        id="website.E001",
                    )
                )
    return issues
