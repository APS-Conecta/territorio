# Territorio

Cartografía territorial y asignación de sectores (OpenStreetMap) — app Nextcloud 34 para el CESFAM.

[![Estado de CI](https://github.com/APS-Conecta/territorio/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/APS-Conecta/territorio/actions/workflows/ci.yml)
[![Última versión](https://img.shields.io/github/v/release/APS-Conecta/territorio)](https://github.com/APS-Conecta/territorio/releases/latest)
[![Licencia: AGPL-3.0-or-later](https://img.shields.io/badge/licencia-AGPL--3.0--or--later-blue)](LICENSE)

![Pantalla principal de Territorio: el mapa y el «Panel de activos comunitarios»](https://aps-conecta.github.io/documentation/_images/territorio.png)

## Qué hace

- Muestra en un mapa de OpenStreetMap el territorio que atiende un CESFAM: las unidades vecinales oficiales, los sectores que dibuja el establecimiento y los lugares de la comuna, como colegios, plazas, farmacias y organizaciones sociales.
- Deriva de la geometría el sector y la unidad vecinal en que cae un lugar y los guarda; mover el lugar o redibujar el sector lo reasigna.
- Conserva el historial de los registros: retirar uno lo saca del mapa sin borrarlo, y «Deshacer» lo devuelve con su historial.
- Importa archivos GeoJSON, KML, KMZ, CSV y ODS en lotes que se pueden deshacer, y exporta la selección en GeoJSON, CSV, KML, KMZ u ODS.

## Estructura

```text
territorio/
├── .githooks/             hook de pre-commit que bloquea archivos secretos
├── .github/               flujos de CI, de publicación y de las comprobaciones de las reglas de agentes y de la voz, y la configuración de Dependabot
├── LICENSES/              texto de la licencia GPL-3.0-or-later de paquetes que se compilan en la interfaz
├── appinfo/               manifiesto de la aplicación (info.xml) y rutas
├── docs/                  ADR, modelo de amenazas, notas de diseño e índice, en inglés
├── img/                   íconos de la aplicación
├── lib/                   servidor en PHP: controladores, servicios, mappers, migraciones y el comando occ
├── src/                   interfaz en Vue y JavaScript, con la copia de aps-common en src/aps/
├── templates/             plantillas PHP de la página principal y de la administración
├── tests/                 pruebas unitarias de PHP y de JavaScript, pruebas de integración, datos y stubs
├── tools/                 programas de líneas de límite y de unidades vecinales (van en la versión publicada), puerta del navegador y comprobaciones de lint
├── vendor/                copia versionada de aps-common en vendor/aps/common/src
├── AGENTS.md              reglas de trabajo para agentes, en inglés
├── CHANGELOG.md           registro de cambios, en inglés
├── CONTEXT.md             glosario del dominio, en inglés
├── Dockerfile.test        imagen de las pruebas de PHP y de las herramientas de estilo
├── Makefile               pruebas, lint, compilación e instancia desechable
├── NOVEDADES.md           novedades de cada versión, en español
├── THIRD-PARTY-NOTICES.md avisos del código de terceros que se empaqueta
├── compose.dev.yaml       instancia desechable de Nextcloud 34 y PostgreSQL 18
├── composer.json          dependencias de PHP
└── package.json           dependencias y scripts de JavaScript
```

## Requisitos

- Nextcloud 34: `appinfo/info.xml` fija en 34 la versión mínima y la máxima.
- PHP 8.1 o posterior con la extensión `zip` (`appinfo/info.xml`); Composer resuelve las dependencias para PHP 8.1 (`composer.json`).
- Para desarrollar: Docker con Docker Compose y GNU Make. Las pruebas de PHP y las herramientas de estilo corren en la imagen PHP 8.3 de `Dockerfile.test`, y la instancia desechable es Nextcloud 34.0.4 con PostgreSQL 18 (`compose.dev.yaml`).
- Node.js 20, 22 o 24 (`package.json`); la publicación compila con Node.js 24.
- `python3` y `jq` en el computador para `make lint` y `make notices`, y Python 3.12 con Playwright 1.64.1 y Chromium para la puerta del navegador (`.github/workflows/ci.yml`).
- aps-common clonado junto a este repositorio, en `../aps-common`, donde lo leen Composer (`composer.json`) y el `Makefile`.

## Instalación

### En la suite

La suite APS Conecta Gestión instala Territorio desde su versión firmada; consulta [gestion-aio](https://github.com/APS-Conecta/gestion-aio).

### En un Nextcloud 34 existente

En Debian o Ubuntu, con Nextcloud instalado en `/var/www/nextcloud`:

1. Descarga la versión firmada y la clave pública de la suite, y verifícalas:

   ```bash
   sudo apt-get update && sudo apt-get install -y signify-openbsd
   cd /tmp
   for f in territorio.tar.gz info.xml SHA256SUMS SHA256SUMS.minisig; do curl -fsSLO "https://github.com/APS-Conecta/territorio/releases/latest/download/$f"; done
   curl -fsSLO https://raw.githubusercontent.com/APS-Conecta/gestion-aio/main/aps/provisionador/apps.pub
   signify-openbsd -V -p apps.pub -m SHA256SUMS -x SHA256SUMS.minisig
   sha256sum -c SHA256SUMS
   ```

2. Copia la aplicación y habilítala:

   ```bash
   sudo tar -xzf territorio.tar.gz -C /var/www/nextcloud/apps
   sudo chown -R www-data:www-data /var/www/nextcloud/apps/territorio
   sudo -u www-data php /var/www/nextcloud/occ app:enable territorio
   ```

3. <a name="configuration"></a>Elige la comuna del establecimiento en **Configuraciones de administración → Territorio**.

<a name="working-on-it"></a>

## Inicio rápido de desarrollo

1. Clona el repositorio y, a su lado, aps-common: `git clone https://github.com/APS-Conecta/territorio.git && git clone https://github.com/APS-Conecta/aps-common.git && cd territorio`.
2. Ejecuta las pruebas de PHP en un contenedor, sin Nextcloud: `make test`.
3. Revisa el estilo de PHP, Python y shell, la sintaxis de PHP y la paleta de las categorías: `make lint`.
4. Instala las dependencias de JavaScript: `npm ci`.
5. Revisa JavaScript y Vue, y ejecuta sus pruebas: `make lint-js && make test-js`.
6. Compila la interfaz y comprueba que `THIRD-PARTY-NOTICES.md` nombra cada paquete incluido: `make notices`.
7. Levanta la instancia desechable en `http://localhost:8083`, con el usuario `admin` y la contraseña `dev`: `make instance-up`.
8. Ejecuta las pruebas de integración contra la base de datos de la instancia: `make test-integration`.
9. Instala Playwright y su Chromium en un entorno de Python: `python3 -m venv ~/.venvs/territorio && . ~/.venvs/territorio/bin/activate && pip install playwright==1.64.1 && playwright install --only-shell chromium`.
10. Con ese entorno activo, ejecuta la puerta del navegador sobre la interfaz compilada: `make test-browser`.
11. Elimina la instancia y sus volúmenes: `make instance-clean`.

CI ejecuta además, en `.github/workflows/ci.yml`, la comprobación de estilo compartida de la organización (job `style`), en `.github/workflows/aps-agent-rules.yml`, la comprobación de las reglas de agentes de la organización, en `.github/workflows/aps-voice-check.yml`, la comprobación de voz de la organización (job `voice`), y en `.github/workflows/aps-loading-check.yml`, la de las esperas (job `loading`).

## Publicación de versiones

Una versión es una etiqueta `v` más la versión de `appinfo/info.xml`; `.github/workflows/release.yml` la compila, la empaqueta, la firma y la publica.

1. Fija la versión nueva (aquí, 0.82.0) en `appinfo/info.xml`; `make test` falla si no tiene la forma X.Y.Z:

   ```bash
   sed -i 's#<version>[0-9.]*</version>#<version>0.82.0</version>#' appinfo/info.xml
   make test
   ```

2. Reúne las notas de `changelog.d/` en la sección de la versión en `CHANGELOG.md` y borra esos archivos, escribe en `NOVEDADES.md` la sección `## 0.82.0 - AAAA-MM-DD` con lo que nota una persona (sin ella, `release.yml` falla) y fusiona el pull request en `main`.
3. Crea y publica la etiqueta desde `main`; solo un administrador de la organización puede crear una etiqueta `v*` (conjunto de reglas `v-tags-owner-only`):

   ```bash
   git switch main
   git pull
   git tag v0.82.0
   git push origin v0.82.0
   ```

4. Aprueba la ejecución como revisor obligatorio del entorno `release`: el flujo comprueba que la etiqueta coincida con `appinfo/info.xml` y que las copias de aps-common coincidan con aps-common, firma `SHA256SUMS` con la clave de aplicaciones, la comprueba contra `apps.pub` de la suite y publica `territorio.tar.gz`, `info.xml`, `SHA256SUMS` y `SHA256SUMS.minisig`.

## Documentación

- [territorio](https://aps-conecta.github.io/documentation/desarrollo/territorio.html), en el sitio de documentación: el diseño en breve, la deuda técnica y los límites, y cómo preparar el entorno, cambiar, probar, publicar y corregir una falla.
- [Territorio](https://aps-conecta.github.io/documentation/usuario/territorio.html): el manual de uso del mapa.
- [Novedades de territorio](https://aps-conecta.github.io/documentation/proyecto/novedades/territorio.html): los cambios visibles, agrupados por versión.
- Junto al código, en inglés: el vocabulario en [`CONTEXT.md`](CONTEXT.md), las decisiones en [`docs/adr/`](docs/adr/) y el índice de los documentos en [`docs/index.md`](docs/index.md).

## Licencia

AGPL-3.0-or-later ([`LICENSE`](LICENSE)). Los componentes de terceros que se empaquetan y sus avisos están en [`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md). Los avisos y licencias de la organización están en el [aviso legal](https://aps-conecta.github.io/documentation/aviso.html).
