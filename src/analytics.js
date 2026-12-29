import { intersectsArea } from './areaGeometry.js'
import { countsFor, matches } from './filters.js'
import { colourOf, DIVISIONS_SLUG, indexSubcategories, treeOf } from './taxonomy.js'

/** Analytics is a personal View of the complete Registry, never the map viewport. */
export function emptyAnalysisFilter() {
	return { query: '', categoryId: '', subcategoryId: '', areaId: '', kind: '', location: '' }
}

/**
 *
 * @param features
 * @param taxonomy
 */
export function inventoryFor(features, taxonomy) {
	const subcategories = indexSubcategories(taxonomy)
	const live = features.filter((feature) => !feature.retired)
	const boundaries = live.filter((feature) => subcategories.get(feature.subcategoryId)?.categorySlug === DIVISIONS_SLUG)
	return {
		assets: live.filter((feature) => subcategories.get(feature.subcategoryId)?.categorySlug !== DIVISIONS_SLUG),
		categories: treeOf(taxonomy),
		subcategories,
		sectors: boundaries.filter((feature) => subcategories.get(feature.subcategoryId)?.slug === 'sector'),
		// «Dentro de» offers every live Zone, whatever its Subcategory (ADR-0023).
		zones: live.filter((feature) => feature.kind === 'zone'),
	}
}

/**
 * The Zone «Dentro de» names, or undefined when none is chosen or it is gone.
 *
 * @param {object} inventory what inventoryFor() returns
 * @param {object} filter the Análisis filter
 */
function analysisArea(inventory, filter) {
	return inventory.zones.find((zone) => String(zone.id) === String(filter.areaId))
}

/**
 * What «Ver en el mapa» draws: the «Dentro de» Zone and the Features found.
 *
 * @param {object} inventory what inventoryFor() returns
 * @param {object} filter the Análisis filter
 */
export function analysisMapFeatures(inventory, filter) {
	const area = analysisArea(inventory, filter)
	return [...(area ? [area] : []), ...filterInventory(inventory, filter)]
}

/**
 *
 * @param inventory
 * @param filter
 */
export function filterInventory(inventory, filter) {
	const area = analysisArea(inventory, filter)
	const category = inventory.categories.find((category) => String(category.id) === String(filter.categoryId))
	const categoryIds = new Set(category?.subcategories.map((subcategory) => subcategory.id) ?? [])
	return inventory.assets.filter((feature) => matches(feature, filter.query, inventory.subcategories)
		&& (!filter.categoryId || categoryIds.has(feature.subcategoryId))
		&& (!filter.subcategoryId || String(feature.subcategoryId) === String(filter.subcategoryId))
		&& (!filter.kind || feature.kind === filter.kind)
		&& (!filter.location || (filter.location === 'located'
			? feature.geometry !== null && feature.geometry !== undefined
			: locationOf(feature, inventory) === filter.location))
		// A Zone is not one of the Features inside itself.
		&& (!filter.areaId || (area !== undefined && feature.id !== area.id && intersectsArea(feature.geometry, area.geometry))))
}

/**
 *
 * @param inventory
 * @param features
 */
export function analysisSummary(inventory, features) {
	const locations = { located: 0, missing: 0, outside: 0, unassessed: 0 }
	for (const feature of features) {
		const status = locationOf(feature, inventory)
		if (status !== 'missing') {
			locations.located++
		}
		if (status in locations) {
			locations[status]++
		}
	}
	return {
		...countsFor(features, inventory.categories),
		locations,
	}
}

/**
 * A row of the table of Sectores, with its places per 1,000 people.
 *
 * @param {number|null} people the registered people, or null while unknown
 * @param {number} places the Features counted
 */
function compared(people, places) {
	return { people, places, rate: people ? places * 1000 / people : null }
}

/**
 * The Sectors side by side: registered people, the Features drawn inside (ADR-0023)
 * and how many of those per 1,000 people (#473).
 *
 * Every filter narrows the Features but one: a Sector chosen in «Dentro de» leaves
 * the others as they are, because they are there to compare it with.
 *
 * @param {object} inventory what inventoryFor() returns
 * @param {object} filter the Análisis filter
 */
export function sectorComparison(inventory, filter) {
	const sectorChosen = inventory.sectors.some((sector) => String(sector.id) === String(filter.areaId))
	const places = filterInventory(inventory, sectorChosen ? { ...filter, areaId: '' } : filter)
	// Sectors may overlap: the total counts a Feature once.
	const counted = new Set()
	const sectors = inventory.sectors.map((sector) => {
		const inside = places.filter((feature) => intersectsArea(feature.geometry, sector.geometry))
		inside.forEach((feature) => counted.add(feature.id))
		return {
			id: sector.id,
			label: sector.name,
			colour: colourOf(sector, inventory.subcategories),
			...compared(sector.population ?? null, inside.length),
		}
	})
	const people = sectors.some((sector) => sector.people === null)
		? null
		: sectors.reduce((sum, sector) => sum + sector.people, 0)
	return { sectors, total: compared(people, counted.size) }
}

export const ANALYSIS_KINDS = [
	{ id: 'place', label: 'Lugar' },
	{ id: 'zone', label: 'Zona' },
]

export const ANALYSIS_LOCATIONS = [
	{ id: 'located', label: 'Con ubicación' },
	{ id: 'missing', label: 'Sin ubicación' },
	{ id: 'outside', label: 'Fuera de sectores conocidos' },
	{ id: 'unassessed', label: 'Sin límites para comparar' },
]

/**
 *
 * @param inventory
 * @param filter
 */
export function analysisChips(inventory, filter) {
	const options = [
		['query', 'Búsqueda', null],
		['categoryId', 'Categoría', inventory.categories],
		['subcategoryId', 'Subcategoría', inventory.categories.flatMap((category) => category.subcategories)],
		['areaId', 'Dentro de', inventory.zones],
		['kind', 'Tipo', ANALYSIS_KINDS],
		['location', 'Ubicación', ANALYSIS_LOCATIONS],
	]
	return options.filter(([key]) => String(filter[key] ?? '').trim() !== '').map(([key, label, choices]) => {
		const choice = choices?.find((choice) => String(choice.id) === String(filter[key]))
		const value = choices === null ? filter[key] : (choice?.label ?? choice?.name ?? 'No disponible')
		return { key, label: `${label}: ${value}` }
	})
}

/**
 *
 * @param feature
 * @param inventory
 */
function locationOf(feature, inventory) {
	if (feature.geometry === null || feature.geometry === undefined) {
		return 'missing'
	}
	const sectors = inventory.sectors.filter((sector) => sector.geometry !== null && sector.geometry !== undefined)
	if (sectors.length === 0) {
		return 'unassessed'
	}
	return sectors.some((sector) => intersectsArea(feature.geometry, sector.geometry)) ? 'inside' : 'outside'
}
