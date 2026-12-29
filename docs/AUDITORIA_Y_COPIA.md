# Auditoría y copia portable de CW Reparaciones

## Alcance revisado

Se revisó la aplicación Django y su configuración: inicio, catálogo y categorías,
detalle de servicios, cobertura, trabajos y videos, proceso, nosotros, contacto,
solicitud guiada, confirmación, páginas legales, rutas SEO, descargas privadas y
Centro de Control administrativo. También se revisaron modelos, formularios,
roles, almacenamiento, archivos, rate limits, respaldos, migraciones, dependencias
y automatización de GitHub Actions.

## Resultado técnico

- Django `check`, `makemigrations --check --dry-run`, `pip check` y
  `check --deploy --fail-level WARNING` con variables de producción de prueba
  pasan sin errores.
- La suite de pruebas automatizadas cubre vistas, modelos/formularios,
  validadores, permisos, cargas, límites, roles, respaldos y exportaciones.
  Ejecutar `python manage.py test --noinput` para repetirla.
- Los archivos del cliente se validan por tamaño, extensión, MIME y firma; las
  imágenes se decodifican y se eliminan sus metadatos al guardar. Los adjuntos
  de solicitudes permanecen fuera de rutas públicas.
- Las solicitudes y el acceso administrativo usan límites persistentes; los
  permisos están separados por rol. Las exportaciones y respaldos viven en
  directorios privados con controles de acceso, caducidad o hash.
- No hay migraciones pendientes de generar. Los videos versionados son los
  derivados públicos autorizados; no forman parte del paquete los originales
  ni los datos operativos locales.
- La suite ejecutada en esta revisión terminó con **118 pruebas aprobadas**.

## Actualización visual del inicio

El hero de la portada incorpora una escena WebGL procedural con una lavadora
estilizada, reflejos azules y ámbar, partículas discretas y un barrido de luz.
El recurso solo se carga en Inicio y no modifica las rutas de negocio, modelos,
permisos ni el Centro de Control. No añade dependencias externas. Si WebGL no
está disponible, permanece el diseño HTML/CSS existente. La animación se pausa
fuera de pantalla o al ocultar la pestaña, reduce resolución y cuadros por
segundo en móvil, y muestra un cuadro estático con `prefers-reduced-motion`.

Esta escena usa geometría implícita y sombreado GLSL; **no es un modelo Blender,
un archivo GLB ni una escena Three.js**, y no debe presentarse como una pieza
fotorealista o como evidencia de un trabajo del negocio. El repositorio no
incluye modelos 3D fuente. La verificación automatizada cubrió la suite Django,
el chequeo del proyecto, las migraciones y la sintaxis JavaScript. La revisión
final del render en navegador quedó pendiente porque el navegador integrado no
conectó y npm no pudo resolver su registro de paquetes en este entorno.

## Pendientes antes de abrir otra instalación al público

La copia contiene el código y los activos públicos necesarios, pero cada nuevo
hosting requiere su propia configuración. Deben definirse allí el secreto,
dominios y orígenes CSRF, HTTPS/proxy, rutas persistentes, correo, mapeos de
archivos y respaldos. Cree un superusuario nuevo; nunca copie la base de datos
de esta máquina para dar acceso.

Antes de recibir información real de clientes, la persona responsable debe
confirmar el aviso y la política de tratamiento, retención/eliminación de datos,
destinatario de notificaciones, cobertura y condiciones comerciales. Conviene
añadir análisis antimalware para adjuntos y probar una restauración de respaldo.
El respaldo integrado protege acceso y comprueba integridad, pero no cifra ni
sustituye una copia externa segura.

El análisis de dependencias de esta revisión fue `pip check` más Dependabot
configurado en GitHub; no se ejecutó un escáner de vulnerabilidades CVE en esta
máquina porque `pip-audit` no está instalado. La auditoría tampoco sustituye una
revisión legal ni una prueba de penetración externa.

## Qué incluye el ZIP

El paquete se crea desde el historial Git y contiene el código, migraciones,
documentación, configuración de ejemplo, pruebas y `public_media/` versionado.
Excluye automáticamente `.env`, base de datos, adjuntos privados, respaldos,
exportaciones, media operativa, `staticfiles/`, entornos virtuales y `output/`.
Los videos dentro de `public_media/` son versiones autorizadas para publicación.

Para producirlo desde PowerShell, ejecuta:

```powershell
.\Tools\package-copy.ps1
```

El archivo queda en `dist/CW-Reparaciones-<commit>.zip` si el árbol está limpio.
Si incluye los cambios locales autorizados del empaquetador, termina en
`-worktree.zip` y contiene esas versiones actuales de los archivos. El script
rechaza cualquier otro cambio no incluido en su lista segura. En otra máquina,
descomprímelo y sigue «Puesta en marcha local» y «Configuración comercial» en
`README.md`. Para una copia productiva, sigue además
`docs/DEPLOY_PYTHONANYWHERE.md`, vuelve a configurar secretos y ejecuta el seed
de medios públicos autorizado. No migres ni restaures datos reales como parte de
la copia de código.
