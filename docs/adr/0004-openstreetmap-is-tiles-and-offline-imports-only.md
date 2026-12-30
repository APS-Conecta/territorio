# OpenStreetMap is a basemap, an offline import source and a search a person runs

- **Status:** accepted (2026-08-06)

The brief cited OSM's API v0.6 and taginfo alongside the tile service, which invites the
assumption that Territorio talks to OSM at runtime — so it is worth stating when it does: only when
a person searches. The server then asks Nominatim, OSM's place search, once for the Comuna and once more for the
region when the Comuna gives few results, under its
[usage policy](https://operations.osmfoundation.org/policies/nominatim/); typing asks nothing, and an
answer enters the Registry only if a person adds it. OSM provides the background tiles, and
OSM-derived features arrive as ordinary GeoJSON Datasets produced by a hand-run Overpass query, which is how the existing 309
OSM-derived features of the first comuna were obtained. The app makes no Overpass calls of its own and never
writes to OSM: live Overpass is a free public service with rate limits and no SLA that would
become a runtime failure mode inside a clinic, and write-back via API v0.6 is a different product
altogether — OAuth against osm.org, changesets, conflict resolution, and permanent public edits
under a named account.

The basemap is OpenStreetMap's tile service, loaded as
[ADR-0021](0021-the-basemap-is-openstreetmaps-tile-service-used-as-its-policy-asks.md) decides.

## Consequences

- Refreshing OSM-derived data is a re-import, governed by ADR-0003.
- taginfo is a research aid used while choosing which OSM tags to query. It is not a dependency.
- The search needs the server to reach the internet. When it cannot, the person reads one line, and the
  map and the records stay as they were.
- Client browsers need internet for the basemap. The map must stay usable, with features and
  geometry intact, when the basemap fails to load.
