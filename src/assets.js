/**
 * Pure functions for Community Assets (Activos Comunitarios) management,
 * sorting, and Omnibox search.
 *
 * Adheres to DRY, KISS, YAGNI, and SOLID.
 */
import { fold } from './filters.js'
import { boundsOfGeometry } from './taxonomy.js'

/**
 * Sorts community assets purely without mutating input array.
 *
 * @param {Array<object>} features
 * @param {object} sortOptions
 * @param sortOptions.sortBy
 * @param sortOptions.sortOrder
 * @return {Array<object>}
 */
export function sortAssets(features = [], { sortBy = 'name', sortOrder = 'asc' } = {}) {
	const sorted = [...features]
	const orderMultiplier = sortOrder === 'desc' ? -1 : 1

	sorted.sort((a, b) => {
		if (sortBy === 'revision') {
			const revA = a.revision ?? 0
			const revB = b.revision ?? 0
			return (revA - revB) * orderMultiplier
		}

		if (sortBy === 'sector') {
			const secA = String(a.sectorName ?? a.sectorId ?? '')
			const secB = String(b.sectorName ?? b.sectorId ?? '')
			return secA.localeCompare(secB, 'es', { sensitivity: 'base' }) * orderMultiplier
		}

		// Default: alphabetical by name
		const nameA = String(a.name ?? '')
		const nameB = String(b.name ?? '')
		return nameA.localeCompare(nameB, 'es', { sensitivity: 'base' }) * orderMultiplier
	})

	return sorted
}

/**
 * Where the map should go to show one record.
 *
 * A record carries GeoJSON `geometry`, never flat `lat`/`lon`: a Place is a
 * Point, a Sector or Unidad Vecinal a Polygon or MultiPolygon, and a record
 * without coordinates has `geometry: null` and is valid (`sin_coordenada`).
 *
 * @param {object|null|undefined} geometry The record's GeoJSON geometry.
 * @return {{kind: 'point', lat: number, lon: number}|{kind: 'bounds', bounds: number[][]}|null}
 *         A point to pan to, an area to fit, or null when there is nowhere to go.
 */
export function viewTargetOf(geometry) {
	const bounds = boundsOfGeometry(geometry)
	if (bounds === null) {
		return null
	}
	if (geometry.type === 'Point') {
		// Longitude first in GeoJSON; 0 is a real coordinate, so no truthiness test.
		const [lon, lat] = geometry.coordinates
		return { kind: 'point', lat, lon }
	}
	return { kind: 'bounds', bounds }
}

/**
 * Matches community assets for the Omnibox.
 *
 * @param {string|null} query
 * @param {object} data
 * @param data.assets
 * @param data.subcategories
 * @param data.limit
 * @return {Array<object>} Results ranked by relevance.
 */
export function matchOmnibox(query, { assets = [], subcategories = new Map(), limit = 8 } = {}) {
	if (!query) {
		return []
	}
	const needle = fold(query).trim()
	if (needle === '') {
		return []
	}

	const results = []

	for (const asset of assets) {
		const sub = subcategories.get(asset.subcategoryId)
		const foldedName = fold(asset.name).trim()
		const foldedAddr = fold(asset.address).trim()
		// The two halves, not `sub.label`: that is the composed "Category ·
		// Subcategory", which would show the category twice in the badge.
		const subLabel = sub?.subcategoryLabel ?? ''
		const catLabel = sub?.categoryLabel ?? ''

		let score = 0
		if (foldedName.startsWith(needle)) {
			score = 95
		} else if (foldedName.includes(needle)) {
			score = 80
		} else if (foldedAddr.includes(needle)) {
			score = 60
		} else if (fold(subLabel).includes(needle) || fold(catLabel).includes(needle)) {
			score = 50
		}

		if (score > 0) {
			results.push({
				id: asset.id,
				name: asset.name,
				address: asset.address,
				categoryLabel: catLabel,
				subcategoryLabel: subLabel,
				score,
			})
		}
	}

	// Sort by score descending
	results.sort((a, b) => b.score - a.score)

	return results.slice(0, limit)
}

/**
 * An OpenStreetMap result as the search box and its card name it: by its name, or by its
 * address while it has none. A result of the region says its city too.
 *
 * @param {object} row One row of the server's answer (OsmResult::toClient()).
 * @param {Map<number, object>} subcategories indexSubcategories()'s index.
 * @return {object} The row with `title`, `kind` («Calle», or the place's Subcategory), the
 *         `address` that is still left to say and the `wholeAddress`, for the form.
 */
export function osmResult(row, subcategories) {
	const kind = row.street ? 'Calle' : subcategories.get(row.subcategoryId)?.subcategoryLabel ?? ''
	return {
		...row,
		title: row.name || row.address || kind,
		kind,
		address: [row.name ? row.address : '', row.city].filter(Boolean).join(', '),
		wholeAddress: row.address,
	}
}
