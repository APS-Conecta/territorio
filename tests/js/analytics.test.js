import { describe, expect, it } from 'vitest'
import { analysisChips, analysisLocations, analysisMapFeatures, emptyAnalysisFilter, filterInventory, inventoryFor, placesToReview, sectorComparison } from '../../src/analytics.js'

const taxonomy = [
	{ id: 1, slug: 'salud', label: 'Salud', color: '#b91c1c', subcategories: [{ id: 11, slug: 'farmacia', label: 'Farmacia' }] },
	{ id: 2, slug: 'educacion', label: 'Educación', color: '#1d4ed8', subcategories: [{ id: 21, slug: 'colegio', label: 'Colegio' }] },
	{ id: 3, slug: 'division_territorial', label: 'Divisiones', subcategories: [
		{ id: 31, slug: 'sector', label: 'Sector' },
		{ id: 32, slug: 'unidad_vecinal', label: 'Unidad Vecinal' },
		{ id: 33, slug: 'custom_area', label: 'Área personalizada' },
	] },
]
const point = (x, y) => ({ type: 'Point', coordinates: [x, y] })
const square = (left, bottom, right, top) => ({ type: 'Polygon', coordinates: [[[left, bottom], [right, bottom], [right, top], [left, top], [left, bottom]]] })
const records = [
	{ id: 1, name: 'Farmacia Peñaflor', subcategoryId: 11, kind: 'place', geometry: point(1, 1) },
	{ id: 2, name: 'Escuela sin ubicación', subcategoryId: 21, kind: 'place', geometry: null },
	{ id: 3, name: 'Escuela fuera', subcategoryId: 21, kind: 'place', geometry: point(20, 20) },
	{ id: 4, name: 'Parque educativo', subcategoryId: 21, kind: 'zone', geometry: square(2, 2, 5, 5) },
	{ id: 5, name: 'Retirado', subcategoryId: 11, geometry: point(1, 1), retired: true },
	{ id: 10, name: 'Sector A', subcategoryId: 31, kind: 'zone', geometry: square(0, 0, 3, 3) },
	{ id: 11, name: 'Sector B', subcategoryId: 31, kind: 'zone', geometry: square(0, 0, 4, 4) },
	{ id: 12, name: 'Unidad 1', subcategoryId: 32, kind: 'zone', geometry: square(0, 0, 3, 3) },
	{ id: 13, name: 'Área A', subcategoryId: 33, kind: 'zone', geometry: square(0, 0, 3, 3) },
]

describe('community asset Analytics', () => {
	it('counts the live inventory independently of map state and excludes every geographic boundary', () => {
		const inventory = inventoryFor(records, taxonomy)
		expect(inventory.assets.map((f) => f.id)).toEqual([1, 2, 3, 4])
		expect(filterInventory(inventory, emptyAnalysisFilter()).map((f) => f.id)).toEqual([1, 2, 3, 4])
	})
	it('combines category, subcategory, accent-insensitive search and shape without mutating the filter', () => {
		const inventory = inventoryFor(records, taxonomy)
		const filter = { ...emptyAnalysisFilter(), categoryId: '2', kind: 'place' }
		expect(filterInventory(inventory, filter).map((f) => f.id)).toEqual([2, 3])
		expect(filterInventory(inventory, { ...filter, subcategoryId: '11' })).toEqual([])
		expect(filterInventory(inventory, { ...emptyAnalysisFilter(), query: 'PENAFLOR' }).map((f) => f.id)).toEqual([1])
		expect(filter.kind).toBe('place')
	})
	it('includes every overlapping sector and area, including zones, without inflating inventory totals', () => {
		const inventory = inventoryFor(records, taxonomy)
		for (const areaId of ['10', '11', '12', '13']) {
			expect(filterInventory(inventory, { ...emptyAnalysisFilter(), areaId }).map((f) => f.id)).toEqual([1, 4])
		}
		const comparison = sectorComparison(inventory, emptyAnalysisFilter())
		expect(comparison.sectors.map((sector) => sector.places)).toEqual([2, 2])
		expect(comparison.total.places).toBe(2)
	})

	describe('the Sectors by places per 1,000 people', () => {
		const people = (a, b) => inventoryFor(records.map((record) => ({ 10: { ...record, population: a, colour: '#1f5fc4' }, 11: { ...record, population: b } })[record.id] ?? record), taxonomy)
		const compare = (inventory, filter = {}) => sectorComparison(inventory, { ...emptyAnalysisFilter(), ...filter })

		it('gives each Sector its rate and the total its own', () => {
			expect(compare(people(4000, 1000))).toEqual({
				sectors: [
					{ id: 10, label: 'Sector A', colour: '#1f5fc4', people: 4000, places: 2, rate: 0.5 },
					{ id: 11, label: 'Sector B', colour: '#949494', people: 1000, places: 2, rate: 2 },
				],
				total: { people: 5000, places: 2, rate: 0.4 },
			})
		})
		it('keeps every Sector beside a chosen one, and counts inside any other Zone', () => {
			const inventory = people(4000, 1000)
			expect(compare(inventory, { areaId: '10' })).toEqual(compare(inventory))
			expect(compare(inventory, { areaId: '10', categoryId: '1' }).sectors.map((sector) => sector.places)).toEqual([1, 1])
			const west = { id: 14, name: 'Área oeste', subcategoryId: 33, kind: 'zone', geometry: square(0, 0, 1.5, 1.5) }
			const withWest = inventoryFor([...records, west], taxonomy)
			expect(compare(withWest, { areaId: '14' }).sectors.map((sector) => sector.places)).toEqual([1, 1])
		})
		it('has no rate without a population or with one of 0', () => {
			const rates = ({ sectors, total }) => [...sectors, total].map(({ people, rate }) => [people, rate])
			expect(rates(compare(people(null, 1000)))).toEqual([[null, null], [1000, 2], [null, null]])
			expect(rates(compare(people(0, 1000)))).toEqual([[0, null], [1000, 2], [1000, 2]])
			expect(rates(compare(people(0, 0)))).toEqual([[0, null], [0, null], [0, null]])
		})
	})

	it('looks inside an ordinary drawn Zone, which is not counted inside itself, and maps it with what it holds', () => {
		const flood = { id: 6, name: 'Zona inundable', subcategoryId: 21, kind: 'zone', geometry: square(0, 0, 1.5, 1.5) }
		const inventory = inventoryFor([...records, flood], taxonomy)
		const filter = { ...emptyAnalysisFilter(), areaId: '6' }
		expect(filterInventory(inventory, filter).map((f) => f.id)).toEqual([1])
		expect(analysisMapFeatures(inventory, filter).map((f) => f.id)).toEqual([6, 1])
		expect(analysisMapFeatures(inventory, emptyAnalysisFilter()).map((f) => f.id)).toEqual([1, 2, 3, 4, 6])
	})

	it('offers the locations that can match, with and without a Sector limit', () => {
		const inventory = inventoryFor(records, taxonomy)
		const found = (among) => analysisLocations(among).map(({ id, label }) => [label, filterInventory(among, { ...emptyAnalysisFilter(), location: id }).map((f) => f.id)])
		expect(found(inventory)).toEqual([
			['Con ubicación', [1, 3, 4]],
			['En un sector', [1, 4]],
			['Fuera de los sectores', [3]],
			['Sin ubicación', [2]],
		])
		const undrawn = { id: 14, name: 'Sector nuevo', subcategoryId: 31, kind: 'zone', geometry: null }
		expect(found(inventoryFor([...records.filter((f) => f.subcategoryId !== 31), undrawn], taxonomy))).toEqual([
			['Con ubicación', [1, 3, 4]],
			['Sin ubicación', [2]],
			['Sin límites para comparar', [1, 3, 4]],
		])
	})

	it('counts what to review under the other filters, never under the location itself', () => {
		const review = (filter, among = records) => placesToReview(inventoryFor(among, taxonomy), { ...emptyAnalysisFilter(), ...filter }).map(({ label, total }) => [label, total])
		expect(review({})).toEqual([['Sin ubicación', 1], ['Fuera de los sectores', 1]])
		expect(review({ location: 'missing' })).toEqual([['Sin ubicación', 1], ['Fuera de los sectores', 1]])
		expect(review({ categoryId: '1' })).toEqual([['Sin ubicación', 0], ['Fuera de los sectores', 0]])
		expect(review({}, records.filter((f) => f.subcategoryId !== 31))).toEqual([['Sin ubicación', 1]])
	})

	it('leaves out a Category with no Subcategory, under which nothing can be filed', () => {
		const bare = { id: 4, slug: 'vacia', label: 'Vacía', color: '#1d4ed8', subcategories: [] }
		expect(inventoryFor(records, [...taxonomy, bare]).categories.map((category) => category.label)).toEqual(['Salud', 'Educación'])
	})

	it('describes every active filter and keeps removed choices visible until explicitly cleared', () => {
		const inventory = inventoryFor(records, taxonomy)
		const filter = { query: ' farmacia ', categoryId: '1', subcategoryId: '11', areaId: '999', kind: 'route', location: 'missing' }
		expect(analysisChips(inventory, filter)).toEqual([
			{ key: 'categoryId', label: 'Salud · Farmacia' },
			{ key: 'areaId', label: 'Dentro de: No disponible' },
			{ key: 'query', label: '«farmacia»' },
			{ key: 'kind', label: 'Línea' },
			{ key: 'location', label: 'Sin ubicación' },
		])
		expect(analysisChips(inventory, { ...emptyAnalysisFilter(), categoryId: '1', areaId: '13' }).map((chip) => chip.label)).toEqual(['Salud', 'Área A'])
		expect(analysisChips(inventory, emptyAnalysisFilter())).toEqual([])
		expect(filterInventory(inventory, filter)).toEqual([])
	})
})
