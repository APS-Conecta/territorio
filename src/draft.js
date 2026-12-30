/**
 * The Feature↔draft↔payload mapping, out of App.vue (L1-26).
 *
 * Server-contract rules with documented drift-bug history (#48, #49) sat in
 * the one file the js suite cannot load (imports.test.js: "nothing in this
 * repo loads a component"). Here they are a pure module: no Vue, no axios,
 * only the taxonomy helpers it always consumed.
 *
 * `toNumber` moves with payload() — it is the Chilean decimal-comma rule the
 * server side of the contract never sees; placeGeometry() is its one caller.
 */
import { isSectorSubcategory } from './taxonomy.js'

/**
 * Chilean keyboards produce a decimal comma; Leaflet and GeoJSON want a dot.
 *
 * @param value
 */
function toNumber(value) {
	const text = String(value ?? '').trim().replace(',', '.')
	if (text === '') {
		return null
	}
	const parsed = Number(text)
	return Number.isFinite(parsed) ? parsed : null
}

/**
 *
 */
export function blankDraft() {
	return {
		id: null,
		name: '',
		subcategoryId: null,
		// Set only for a drawn shape. A Place carries lat/lon instead, which
		// is what the form offers when this is null.
		geometry: null,
		colour: null,
		sectorId: null,
		unidadVecinalId: null,
		lat: '',
		lon: '',
		locationQuality: 'exacta',
		address: '',
		phone: '',
		email: '',
		contactPerson: '',
		contactRole: '',
		openingHours: '',
		notes: '',
		sourceRef: '',
		limit: '',
		population: '',
		populationDate: '',
	}
}

/**
 * A place found in OpenStreetMap as the new Place's form starts with it.
 *
 * @param {object} place osmResult()'s
 */
export function draftFromOsm(place) {
	return {
		...blankDraft(),
		name: place.name,
		subcategoryId: place.subcategoryId,
		address: place.wholeAddress,
		lat: place.lat.toFixed(7),
		lon: place.lon.toFixed(7),
		// The words that make an export name the licence (OsmAttribution.php).
		sourceRef: 'OpenStreetMap',
	}
}

/**
 * A stored record as the form edits it.
 *
 * @param feature
 */
export function draftFrom(feature) {
	const isPoint = feature.geometry?.type === 'Point'
	const [lon, lat] = isPoint ? feature.geometry.coordinates : [null, null]

	return {
		id: feature.id,
		name: feature.name,
		subcategoryId: feature.subcategoryId,
		geometry: isPoint ? null : (feature.geometry ?? null),
		colour: feature.colour ?? null,
		// Read-only, shown rather than edited (ADR-0008). Carried on the draft
		// so the sidebar can name them without asking the server again.
		sectorId: feature.sectorId ?? null,
		unidadVecinalId: feature.unidadVecinalId ?? null,
		lat: lat === null ? '' : String(lat),
		lon: lon === null ? '' : String(lon),
		// Revisited for #23, now that the map draws the Exactitud, and kept.
		//
		// `sin_coordenada` is derived from having no geometry and never
		// chosen (`LocationQuality`, `FeatureService::applyGeometry`), so the
		// picker offers two options and NcSelect already falls back to
		// «Exacta» when it is handed a third. The draft has to agree with
		// what the sidebar is showing, because `payload()` spreads the whole
		// draft: left as `sin_coordenada`, the first coordinate a person types
		// into this record would be posted alongside a quality the server
		// refuses outright — «Exactitud desconocida» — while the screen said
		// «Exacta». The record that keeps no coordinate is unaffected either
		// way: an empty geometry re-derives `sin_coordenada` on the server.
		//
		// #83 gave the Exactitud a door of its own, but not to this caller:
		// it opens only when `geometry` is absent from the request, and
		// `payload()` always sends the key.
		locationQuality: feature.locationQuality === 'sin_coordenada'
			? 'exacta'
			: (feature.locationQuality ?? 'exacta'),
		address: feature.address ?? '',
		phone: feature.phone ?? '',
		email: feature.email ?? '',
		contactPerson: feature.contactPerson ?? '',
		contactRole: feature.contactRole ?? '',
		openingHours: feature.openingHours ?? '',
		notes: feature.notes ?? '',
		sourceRef: feature.sourceRef ?? '',
		limit: feature.limit ?? '',
		population: feature.population ?? '',
		populationDate: feature.populationDate ?? '',
	}
}

/**
 * The draft as the wire wants it.
 *
 * The Sector-only limit and population rule and the drawn-shape-wins rule are the contract's
 * own: see the comments where each is applied.
 *
 * @param draft
 * @param taxonomy
 */
export function payload(draft, taxonomy) {
	// The URL addresses the record, so the body never says `id`: NC 34's
	// dispatcher binds body parameters onto controller arguments by name,
	// and an integer `id` colliding with the route's `string $id` is a
	// TypeError on the invocation line — a bare 400 no log at Warning
	// level ever explains. The draft keeps its id; only the wire is silent.
	// eslint-disable-next-line no-unused-vars -- omitting the key is the point
	const { id, limit, population, populationDate, ...record } = draft

	return {
		...record,
		colour: draft.colour ?? '',
		// Sent only for something that is a Sector RIGHT NOW, so a Sector
		// re-classified as a colegio posts no Limit or population onto a record
		// that cannot have one — they are destructured out of `record` above
		// precisely so this guard governs the only copy that travels.
		...(isSectorSubcategory(taxonomy, draft.subcategoryId) ? { limit, population, populationDate } : {}),
		// A drawn shape wins over the coordinate fields, which the form does
		// not even show for one.
		geometry: draft.geometry ?? placeGeometry(draft),
	}
}

/**
 * The geometry a draft's coordinate fields make, or null while either is empty
 * or not a number: what saving sends, and where the new Place's pin stands (#315).
 * GeoJSON orders positions [longitude, latitude] — the reverse of how they are
 * said out loud, and of the form's field order.
 *
 * @param {{lat: string, lon: string}} draft the draft's coordinate fields
 * @return {{type: string, coordinates: number[]}|null}
 */
export function placeGeometry(draft) {
	const lat = toNumber(draft.lat)
	const lon = toNumber(draft.lon)
	return lat === null || lon === null ? null : { type: 'Point', coordinates: [lon, lat] }
}
