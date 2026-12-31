# OpenStreetMap is a basemap, an offline import source and a search

- **Status:** accepted (2026-08-06)

The brief cited OSM's API v0.6 and taginfo alongside the tile service, which invites the
assumption that Territorio talks to OSM at runtime — so it is worth stating when it does: only when
a person searches. Typing asks the centre's own Place search, and only a person who
chooses «Buscar «…» en OpenStreetMap» asks OpenStreetMap: the server then asks Nominatim, its public
search service, once for the Comuna and once more for all of Chile when the Comuna gives few results, under its
[usage policy](https://operations.osmfoundation.org/policies/nominatim/), which forbids asking it at every
key. An answer enters the Registry only if a person adds it. OSM provides the background tiles, and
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
- The search a person runs in OpenStreetMap needs the server to reach the internet. When it cannot, the
  person reads one line, and the map and the records stay as they were.
- The search while typing needs a Place search in the centre and no internet. With none, or when it fails,
  the records are listed and the search in OpenStreetMap is still offered.
- Client browsers need internet for the basemap. The map must stay usable, with features and
  geometry intact, when the basemap fails to load.
