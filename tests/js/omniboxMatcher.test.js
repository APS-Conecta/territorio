import { describe, expect, it } from 'vitest'
import {
	matchOmnibox,
	osmResult,
} from '../../src/assets.js'

describe('Omnibox Unified Matcher (pure logic)', () => {
	const sampleSubcategories = new Map([
		// The shape indexSubcategories() builds: `label` is the composed name.
		[11, { label: 'Salud · CESFAM', subcategoryLabel: 'CESFAM', categoryLabel: 'Salud' }],
		[21, { label: 'Educación · Colegio', subcategoryLabel: 'Colegio', categoryLabel: 'Educación' }],
	])

	const sampleAssets = [
		{
			id: 1,
			name: 'CESFAM Central',
			subcategoryId: 11,
			address: 'Av. Libertador 100',
		},
		{
			id: 2,
			name: 'Colegio Libertador',
			subcategoryId: 21,
			address: 'Calle Nueva 20',
		},
		{
			id: 3,
			name: 'Farmacia Libertador',
			subcategoryId: 11,
			address: 'Pasaje Corto 5',
		},
	]

	it('returns empty array when query is empty or whitespace', () => {
		expect(matchOmnibox('', { assets: sampleAssets, subcategories: sampleSubcategories })).toEqual([])
		expect(matchOmnibox('   ', { assets: sampleAssets, subcategories: sampleSubcategories })).toEqual([])
		expect(matchOmnibox(null, { assets: sampleAssets, subcategories: sampleSubcategories })).toEqual([])
	})

	it('matches by name first, then by address', () => {
		const results = matchOmnibox('Libertador', { assets: sampleAssets, subcategories: sampleSubcategories })

		expect(results.map((result) => result.id)).toEqual([2, 3, 1])
	})

	it('prioritizes exact prefix matches over substring matches', () => {
		const results = matchOmnibox('Farmacia', {
			assets: [{ id: 4, name: 'Antigua Farmacia', subcategoryId: 11 }, ...sampleAssets],
			subcategories: sampleSubcategories,
		})

		expect(results.map((result) => result.id)).toEqual([3, 4])
	})

	it('respects the limit option', () => {
		const results = matchOmnibox('Libertador', {
			assets: sampleAssets,
			subcategories: sampleSubcategories,
			limit: 2,
		})
		expect(results.length).toBe(2)
	})

	it('decorates matched assets with their category and subcategory labels', () => {
		const results = matchOmnibox('CESFAM Central', {
			assets: sampleAssets,
			subcategories: sampleSubcategories,
		})
		expect(results[0].subcategoryLabel).toBe('CESFAM')
		expect(results[0].categoryLabel).toBe('Salud')
	})

	it('identifies an asset by id alone, since its position lives in its geometry', () => {
		const [asset] = matchOmnibox('CESFAM Central', {
			assets: sampleAssets,
			subcategories: sampleSubcategories,
		})
		expect(asset.id).toBe(1)
		expect(asset).not.toHaveProperty('lat')
		expect(asset).not.toHaveProperty('lon')
	})

	it('badges an asset with its own subcategory label, not the composed one', () => {
		const [asset] = matchOmnibox('Colegio Libertador', {
			assets: sampleAssets,
			subcategories: sampleSubcategories,
		})
		expect(asset.subcategoryLabel).toBe('Colegio')
		expect(asset.categoryLabel).toBe('Educación')
	})
})

describe('osmResult', () => {
	const subcategories = new Map([[7, { subcategoryLabel: 'Farmacia' }]])
	const place = { street: false, name: 'Cruz Verde', address: 'Picarte 445', subcategoryId: 7 }

	it.each([
		['a named place', place, ['Cruz Verde', 'Farmacia', 'Picarte 445']],
		['a place with no name, by its address', { ...place, name: '' }, ['Picarte 445', 'Farmacia', '']],
		['a place with neither, by its Subcategory', { ...place, name: '', address: '' }, ['Farmacia', 'Farmacia', '']],
		['a place of the region, with its city', { ...place, city: 'Osorno' }, ['Cruz Verde', 'Farmacia', 'Picarte 445, Osorno']],
		['a place of the region with no name', { ...place, name: '', city: 'Osorno' }, ['Picarte 445', 'Farmacia', 'Osorno']],
		['a place of the region with no address', { ...place, address: '', city: 'Osorno' }, ['Cruz Verde', 'Farmacia', 'Osorno']],
		['a street', { street: true, name: 'Picarte', address: '', subcategoryId: null }, ['Picarte', 'Calle', '']],
	])('names %s', (_, row, wanted) => {
		const { title, kind, address } = osmResult(row, subcategories)
		expect([title, kind, address]).toEqual(wanted)
	})
})
