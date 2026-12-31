// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later
import { parse } from '@vue/compiler-sfc'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createRenderer, h, nextTick, reactive } from 'vue'
import { matchOmnibox } from '../../src/assets.js'

/**
 * The row the arrows marked in the search box, while the lists around it change (#513).
 *
 * Only the component's own script runs, with no template: what is asserted is the row it names for
 * aria-activedescendant and what Enter emits. tools/browser-check.py drives the real box.
 */
const omnibox = fileURLToPath(new URL('../../src/components/OmniboxControl.vue', import.meta.url))
const script = parse(readFileSync(omnibox, 'utf8')).descriptor.script.content
	.replace(/^import .*$/gm, '')
	.replace('export default', 'return')
const OmniboxControl = {
	...new Function('matchOmnibox', 'NcButton', 'NcIconSvgWrapper', 'Spinner', script)(matchOmnibox),
	setup: undefined,
	render: () => null,
}
const { createApp } = createRenderer({ createComment: () => ({}), insert() {}, parentNode: () => null, nextSibling: () => null })

/** The search box with «plaza» typed, and what it is given, which a test then changes. */
function typed(assets, places) {
	const given = reactive({ modelValue: 'plaza', assets, places, canAskOsm: true, onSelectAsset: vi.fn(), onSelectOsm: vi.fn() })
	const box = createApp({ render: () => h(OmniboxControl, { ...given, ref: 'box' }) }).mount({}).$refs.box
	return { given, box }
}

async function press(box, delta, times) {
	for (let i = 0; i < times; i++) {
		await box.navigateResults(delta)
	}
}

const record = (id, name) => ({ id, name, address: '' })
const option = (index) => `territorio-omnibox-list-option-${index}`

describe('the row the arrows marked', () => {
	beforeEach(() => vi.stubGlobal('document', { getElementById: () => null }))

	it('stays a place of OpenStreetMap when a record arrives above it, and Enter opens it', async () => {
		const { given, box } = typed([record(1, 'Plaza Sur')], [{ title: 'Plaza Norte' }, { title: 'Plaza Oriente' }])
		await press(box, 1, 2)
		expect(box.activeOptionId).toBe(option(1))

		given.assets = [...given.assets, record(2, 'Plaza Alta')]
		await nextTick()

		expect(box.activeOptionId).toBe(option(2))
		box.openRow()
		expect(given.onSelectOsm.mock.calls).toEqual([[{ title: 'Plaza Norte' }]])
	})

	it('stays a record when a better match arrives above it, and Enter opens it', async () => {
		const { given, box } = typed([record(1, 'La Plaza')], [])
		await press(box, 1, 1)

		given.assets = [...given.assets, record(2, 'Plaza Alta')]
		await nextTick()

		expect(box.activeOptionId).toBe(option(1))
		box.openRow()
		expect(given.onSelectAsset.mock.calls).toEqual([[expect.objectContaining({ id: 1 })]])
	})

	it('is none once that row is gone, and Enter opens the first', async () => {
		const { given, box } = typed([1, 2, 3, 4].map((id) => record(id, `Plaza ${id}`)), [{ title: 'Plaza Norte' }])
		await press(box, 1, 4)
		expect(box.activeOptionId).toBe(option(3))

		given.assets = []
		await nextTick()

		expect(box.activeOptionId).toBeNull()
		box.openRow()
		expect(given.onSelectOsm.mock.calls).toEqual([[{ title: 'Plaza Norte' }]])
		expect(given.onSelectAsset).not.toHaveBeenCalled()
	})

	it('stays the last one, which asks OpenStreetMap, wherever it goes', async () => {
		const { given, box } = typed([record(1, 'Plaza Sur')], [{ title: 'Plaza Norte' }])
		await press(box, -1, 1)
		expect(box.activeOptionId).toBe(option(2))

		given.assets = [...given.assets, record(2, 'Plaza Alta')]
		await nextTick()
		expect(box.activeOptionId).toBe(option(3))

		given.places = []
		await nextTick()
		expect(box.activeOptionId).toBe(option(2))
	})
})
