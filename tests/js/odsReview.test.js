import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { classificationsFor, decisionsForPreview } from '../../src/odsReview.js'

function row(number, name, extra = {}) {
	return {
		row: number,
		name,
		id: null,
		status: 'new',
		errors: [],
		changes: [],
		input: { name, subcategoryId: 1 },
		...extra,
	}
}

describe('ODS preview review choices', () => {
	it('keeps skipped rows skipped and preserves explicit clearing when another classification is corrected', () => {
		const skipped = row(2, 'Intentionally skipped')
		const updating = row(3, 'Keep selected', { id: 42, status: 'update' })
		const invalid = row(4, 'Classification to correct', { status: 'invalid', errors: ['Unknown classification'] })
		const acknowledged = row(5, 'Selected row')
		const previous = { rows: [skipped, updating, invalid, acknowledged] }
		const decisions = [
			{ row: 3, clear: ['phone'] },
			{ row: 5, clear: [] },
		]
		const revised = { rows: [skipped, updating, row(4, 'Classification to correct', { input: { name: 'Classification to correct', subcategoryId: 9 } }), acknowledged] }

		expect(decisionsForPreview(revised, previous, decisions)).toEqual([
			{ row: 3, clear: ['phone'] },
			{ row: 5, clear: [] },
		])
		expect(decisions).toEqual([
			{ row: 3, clear: ['phone'] },
			{ row: 5, clear: [] },
		])
	})
	it('requires a fresh decision when reviewed data changes', () => {
		const first = row(2, 'Edited input')
		const second = row(3, 'Renamed row')
		const previous = { rows: [first, second] }
		const decisions = [
			{ row: 2, clear: ['notes'] },
			{ row: 3, clear: [] },
		]
		const revised = { rows: [
			{ ...first, input: { ...first.input, subcategoryId: 9 } },
			{ ...second, input: { ...second.input, name: 'Another name' } },
		] }
		expect(decisionsForPreview(revised, previous, decisions)).toEqual([])
	})

	it('initially selects only valid rows', () => {
		expect(decisionsForPreview({ rows: [
			row(2, 'Ready'),
			row(3, 'Invalid', { status: 'invalid' }),
		] })).toEqual([{ row: 2, clear: [] }])
	})
})

describe('the classifications a row can be corrected to', () => {
	const place = { id: 1, label: 'Salud · CESFAM', sector: false }
	const sector = { id: 2, label: 'División territorial · Sector', sector: true }
	const preview = { classifications: [place, sector] }

	it('offers Sector on a row that updates an exported Sector', () => {
		expect(classificationsFor(preview, row(2, 'Sector Norte', { status: 'invalid', sector: true }))).toEqual([sector])
	})

	it('does not offer Sector on a Place row', () => {
		expect(classificationsFor(preview, row(3, 'CESFAM', { status: 'invalid', sector: false }))).toEqual([place])
	})

	// Source text, as in sidebar.test.js: nothing in this repo mounts a component.
	it('is what the review\'s select lists', () => {
		const review = readFileSync(fileURLToPath(new URL('../../src/components/OdsReview.vue', import.meta.url)), 'utf8')
		expect(review).toContain(':options="classificationsFor(preview, row)"')
	})
})
