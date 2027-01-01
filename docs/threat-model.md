# Threat model

*What an attacker would want from this repository, and where they would try. Read before any security
work.*

## Data this repository holds

- **Territorial records:** features, categories, subcategories, boundaries, import
  batches, revisions and a change cursor. Tables: `territorio_feature`, `territorio_category`,
  `territorio_subcategory`, `territorio_dataset`, `territorio_import`,
  `territorio_revision`, `territorio_cursor` (`lib/Migration/`).
- **Personal data:** the names, mobile numbers and e-mail addresses of junta de vecinos presidents
  and secretaries — "personal data under Chilean law"
  (`docs/adr/0006-contact-exports-are-confirmed-and-recorded.md:7`).
- **The export log** (`territorio_export`): who took contact data out, and when
  (`docs/adr/0012-the-export-log-is-its-own-table-not-a-revision.md`).
- **Each person's last extent** (centre and zoom), in their own Nextcloud user settings, with a copy in
  their browser under their user id.
- **No patient data.**

## What an attacker wants

1. **The contact list**, in bulk: an export of contact fields without the password confirmation, or
   without a log line, or a read path that leaks them.
2. **Patient data elsewhere in the same Nextcloud.** The path is acting in a staff session: XSS
   through stored names, notes or imported KML/CSV rendered on the map, or a forged request.
3. **Silent tampering**: changing or deleting features, categories or boundaries without a revision,
   or reverting an import, so the map the CESFAM uses is wrong.
4. **Admin-only actions** (comuna, the search service's address, the export log) by a non-admin.

## Entry points

A route without `#[NoAdminRequired]` is admin-only: that attribute is what opens a route to every user.

| Entry point | Who can call it | Guard |
|---|---|---|
| Pages: `GET /` (`PageController`) | logged-in users | `#[NoAdminRequired]`, `#[NoCSRFRequired]` (GET) |
| Last extent: `PUT /last-extent` (`PageController::keepLastExtent`) | every logged-in user, their own only | `#[NoAdminRequired]`; CSRF; the session names the person, never the body; only numbers in range are kept |
| Features: `POST /features`, `PUT/DELETE /features/{id}`, restore, history (`FeatureController`) | **every logged-in user** (ADR-0005: same rights for all) | `#[NoAdminRequired]`; CSRF on writes |
| Categories: `POST /categories`, `PUT/DELETE /categories/{slug}`; subcategories: `POST /categories/{slug}/subcategories`, `PUT/DELETE /categories/{slug}/subcategories/{subSlug}` (`CategoryController`) | every logged-in user | `#[NoAdminRequired]`; removal refused while records exist (ADR-0016) |
| Import: `POST /import`, `GET /import/batches`, `POST /import/{id}/revert` (`ImportController`) | every logged-in user | `#[NoAdminRequired]`; parsers `KmlReader` (`LIBXML_NONET`, #153), `CsvReader`, `Kmz` |
| ODS template: `GET /ods/template` (`OdsController::template`) | every logged-in user | `#[NoAdminRequired]`; CSRF |
| ODS review: `POST /ods/preview`, `POST /ods/revise`, `POST /ods/commit` (`OdsController`) | every logged-in user | `#[NoAdminRequired]`; CSRF; `preview` takes a file sent in the request or one the caller can open in their own Nextcloud Files, shared ones included, up to 8 MiB (`ImportFiles`); `revise` and `commit` read the spreadsheet only from the preview kept in the caller's session and refuse without its current token; from the request, `revise` takes `row` and `subcategoryId`, and `commit` takes `decisions`; `commit` refuses when the Registry or the taxonomy changed since the preview (`OdsImportService::commit`) |
| Export: `POST /export`, **`POST /export/contacts`** (`ExportController`) | every logged-in user | contact export: `#[PasswordConfirmationRequired(strict: true)]` plus a log row (ADR-0006, ADR-0012) |
| Export log: `GET /export/history` (`ExportController::history`) | **admins only** | no `#[NoAdminRequired]`, deliberately (`lib/Controller/ExportController.php:64-68`) |
| OpenStreetMap search: `POST /osm-search` (`OsmSearchController`) | every logged-in user | `#[NoAdminRequired]`; CSRF; a text of 1 to 200 characters and four degrees in range, and nothing else of the request is used; the limits of the fetch are under «Trust boundaries» |
| Place search: `POST /place-search` (`OsmSearchController`) | every logged-in user | `#[NoAdminRequired]`; CSRF; the same text and four degrees, and nothing else of the request is used; the limits of the fetch are under «Trust boundaries» |
| Whole street: `POST /place-search/street` (`OsmSearchController::street`) | every logged-in user | `#[NoAdminRequired]`; CSRF; the same text and four degrees, the four of the street's own line, and a city that is only compared; nothing else of the request is used; the limits of the fetch are under «Trust boundaries» |
| Boundaries: `GET /boundaries`; changes: `GET /changes` | every logged-in user | `#[NoAdminRequired]` |
| Admin settings: `PUT /settings/comuna`, `PUT /settings/osm-search` (`AdminSettingsController`) | **admins only** | no `#[NoAdminRequired]` and no `#[NoCSRFRequired]`, on purpose (see the `AdminSettingsController` class docblock) |
| CLI `occ territorio:import` (`lib/Command/Import.php`) | server operators | shell access |
| CLI `php tools/boundary-features.php` and `php tools/comuna-cut.php`, shipped in the release | server operators | shell access; `main()` runs only under PHP's `cli` SAPI, so a web request to either file does nothing |

## Trust boundaries

- **Imported files are untrusted:** ODS/KML/KMZ (zip), CSV and XML from any staff member. Parse with
  network access off; reject entity expansion and zip bombs. ODS also bounds expanded rows, cells
  and text, rejects formulas, and validates selected changes again under the revision lock before
  committing. Preview tokens belong to the authenticated session and expire after 30 minutes.
- **Stored text is untrusted on output:** names are shown in Leaflet tooltips, and Leaflet writes
  string content with `innerHTML`. Tooltips get a DOM text node, which cannot be parsed as markup
  (`TerritorioMap.vue`, the `bindTooltip(document.createTextNode(…))` calls, #62). The map's credit
  is markup the app owns, a constant in `src/basemap.js`, never stored text.
- **The basemap is OpenStreetMap's tile service, loaded by every user's browser** (ADR-0021). No
  setting names it, so an administrator cannot point browsers at a host of their choosing: there is
  no tile-injection surface from configuration, and the page's
  Content-Security-Policy allows images from that one host and adds nothing else.
- **Tile privacy:** each tile request tells OpenStreetMap which tile is wanted and which instance
  asked. A tile coordinate places a viewport to roughly 300 m at zoom 17, and the instance's origin
  travels as `Referer` (`referrerPolicy: 'origin'`, which the Tile Usage Policy asks for). No record,
  name or contact detail does. This is accepted with the dependency; ADR-0021 rejects the
  alternative, a self-hosted archive.
- **The search in OpenStreetMap is one of the app's two server-side requests** (ADR-0004,
  `lib/Service/OsmSearchService.php`), sent when a person asks. The host comes from the app setting
  `osm_search_url` (`lib/Service/OsmSearchAddress.php`), whose default is OpenStreetMap's public service.
  Only an administrator reads or writes it, on the administration page or with `occ`; the map's page says
  only whether the search is on. Empty switches it off, and the route then refuses and asks nobody.
  Nextcloud does not block a local address where the suite allows local servers, so the setting can point
  the server at any host and port it reaches, its own network included, with a `GET` for a path that ends
  in `/search`. What limits that: the address is `http` or `https` with no user, password, query or
  fragment, checked when it is saved and again when it is asked; no redirect is followed; and each of the
  one or two requests of a search ends at 10 seconds or 2 MB. At most one request per second leaves, whoever
  asks (`lib/Service/OsmSearchPace.php`): one whose turn is more than 5 seconds off fails at once, so that
  waiting searches do not hold the PHP workers. The answer is untrusted: only a name, an address, a city, a
  Subcategory and coordinates reach the browser, as text and numbers.
- **The Place search is the other** (`OsmSearchService::searchPlaces()`), sent while a person types, from
  the third letter. Its address comes from the app setting `place_search_url`, which the suite writes, no
  page shows and only an administrator can change, with `occ`; the map's page says only whether there is
  one. Nextcloud's block of local addresses is lifted for this request alone, so that setting can point the
  server at any host and port it reaches, with a `GET` for a path that ends in `/api`. The address passes
  the same check when it is asked, no redirect is followed, and each of the three or four requests of a text
  ends at 3 seconds or 2 MB, and all of them at 6 seconds. They wait for no turn, so a person who types holds
  a PHP worker for 6 seconds at most each time. A street chosen there is asked for once more
  (`OsmSearchService::wholeStreet()`), one box after another while an answer is full, under the same limits for
  each request and the same 6 seconds for all. Without that setting, or with `osm_search_url` empty, nobody
  is asked. Its answer is as untrusted as OpenStreetMap's, and the same fields of it reach the browser.
- **Search privacy:** a person may type a neighbour's name or address. While typing it goes to the Place
  search alone, in the suite's own network. When a person asks OpenStreetMap, the text and one box leave
  the centre: the Comuna extent, or the area on screen when no Comuna is set. When the Comuna gives few
  results, or the area on screen does, the text leaves once more, for all of Chile, with the OpenStreetMap ids
  already returned and no box. The request comes from the server's address, under a User-Agent that names the
  app and its version and not the centre. The text is in neither the web server's log, since each route is a `POST`,
  nor in the app's: a failure logs the kind of error alone. A good answer of OpenStreetMap stays a day in
  Nextcloud's distributed cache, under a hash of what was asked; an answer of the Place search is not
  kept.
- **The platform (Nextcloud)** owns authentication, sessions, CSRF tokens and password confirmation.

## Accepted risks

- **Every logged-in user has the same rights to view, edit and delete territorial records.** This is
  ADR-0005; the exception is the contact export (ADR-0006).
- **Viewing contacts is unrestricted** inside the app, "because phoning a junta is the point"
  (ADR-0006). Only exports are confirmed and logged.
