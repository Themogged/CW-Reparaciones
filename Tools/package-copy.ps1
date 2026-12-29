param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot "..\dist")
)

$ErrorActionPreference = "Stop"
$repositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$gitRoot = (& git -C $repositoryRoot rev-parse --show-toplevel).Trim()
if ($LASTEXITCODE -ne 0 -or -not $gitRoot) {
    throw "No se pudo identificar la raíz Git del proyecto."
}

$commit = (& git -C $repositoryRoot rev-parse --short HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or -not $commit) {
    throw "No se pudo identificar el commit que se va a empaquetar."
}

$includedLocalFiles = @(
    ".gitignore",
    "Tools/package-copy.ps1",
    "docs/AUDITORIA_Y_COPIA.md",
    "static/website/css/main.css",
    "static/website/js/cw-cinematic.js",
    "templates/website/base.html",
    "templates/website/home.html"
)
$pendingChanges = @(& git -C $repositoryRoot status --porcelain=v1 --untracked-files=all)
if ($LASTEXITCODE -ne 0) {
    throw "No se pudo revisar el estado local antes de empaquetar."
}
$unexpectedChanges = @(
    $pendingChanges | ForEach-Object {
        if ($_.Length -ge 4) { $_.Substring(3).Trim('"') }
    } | Where-Object { $_ -and $_ -notin $includedLocalFiles }
)
if ($unexpectedChanges.Count -gt 0) {
    throw "Hay cambios locales ajenos a la preparación del paquete: $($unexpectedChanges -join ', ')"
}

$destination = [System.IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $destination -Force | Out-Null
$packageVersion = if ($pendingChanges.Count -gt 0) { "$commit-worktree" } else { $commit }
$archivePath = Join-Path $destination "CW-Reparaciones-$packageVersion.zip"
if (Test-Path -LiteralPath $archivePath) {
    throw "El paquete ya existe: $archivePath. Muévelo o elimínalo antes de volver a generarlo."
}

$prefix = "CW-Reparaciones-$packageVersion/"
& git -C $repositoryRoot archive --format=zip "--prefix=$prefix" "--output=$archivePath" HEAD
if ($LASTEXITCODE -ne 0) {
    throw "Git no pudo crear el archivo portable."
}

try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $archive = [System.IO.Compression.ZipFile]::Open(
        $archivePath,
        [System.IO.Compression.ZipArchiveMode]::Update
    )
    try {
        foreach ($relativePath in $includedLocalFiles) {
            $entryName = $prefix + $relativePath.Replace("\", "/")
            foreach ($oldEntry in @($archive.Entries | Where-Object { $_.FullName -eq $entryName })) {
                $oldEntry.Delete()
            }

            $entry = $archive.CreateEntry($entryName, [System.IO.Compression.CompressionLevel]::Optimal)
            $source = [System.IO.File]::OpenRead((Join-Path $repositoryRoot $relativePath))
            $target = $entry.Open()
            try {
                $source.CopyTo($target)
            }
            finally {
                $target.Dispose()
                $source.Dispose()
            }
        }
    }
    finally {
        $archive.Dispose()
    }

    $archive = [System.IO.Compression.ZipFile]::OpenRead($archivePath)
    try {
        $names = @($archive.Entries | ForEach-Object { $_.FullName })
        $requiredFiles = @(
            ($prefix + "manage.py"),
            ($prefix + "README.md"),
            ($prefix + "requirements.txt"),
            ($prefix + "Tools/package-copy.ps1"),
            ($prefix + "docs/AUDITORIA_Y_COPIA.md")
        )
        foreach ($requiredFile in $requiredFiles) {
            if ($requiredFile -notin $names) {
                throw "Falta un archivo esencial en el paquete: $requiredFile"
            }
        }

        $privatePath = "(^|/)(?:\.env(?:\.(?!example(?:\.|/|$))[^/]*)?|secrets|db\.sqlite3[^/]*|private_uploads|private_backups|private_exports|private_imports|media|staticfiles|output|dist|\.venv|venv)(/|$)"
        $unsafeEntries = @($names | Where-Object { $_ -match $privatePath })
        if ($unsafeEntries.Count -gt 0) {
            throw "El paquete contiene rutas locales o privadas: $($unsafeEntries -join ', ')"
        }
    }
    finally {
        $archive.Dispose()
    }
}
catch {
    Remove-Item -LiteralPath $archivePath -Force -ErrorAction SilentlyContinue
    throw
}

Write-Output "Paquete portable creado y revisado: $archivePath"
