import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

/**
 * The Omnibox, and the two controls it replaced: Leaflet's «Buscar una calle»
 * (SearchControl.vue) and Geoman's own toolbar button.
 *
 * Which rows match is assets.js's to decide, and omniboxMatcher.test.js covers it.
 * These keep the Omnibox and the map clear of the things that were each a bug
 * elsewhere: a map move with no guard for a map that is not built yet, and an
 * imported name parsed as markup (#62). They carry over what
 * search-control.test.js pinned.
 *
 * Source text, for the reason sidebar.test.js gives: nothing in this repo mounts
 * a component. That a pick really lands on its record is
 * tools/browser-check.py --only redesign's.
 */
// fileURLToPath, not .pathname: see imports.test.js.
const SRC = fileURLToPath(new URL('../../src/', import.meta.url))
const read = (path) => readFileSync(`${SRC}${path}`, 'utf8')

const omnibox = read('components/OmniboxControl.vue')
const map = read('components/TerritorioMap.vue')

/** The body of one method, from its name to the next method at the same indent. */
function methodOf(source, name) {
	const at = source.search(new RegExp(`\\n\\t\\t(async )?${name}\\(`))
	expect(at, `${name}() is in the file`).toBeGreaterThan(-1)
	return source.slice(at, source.indexOf('\n\t\t},', at))
}

describe('where a pick takes the map', () => {
	const fit = methodOf(map, 'fitStreetBounds')

	/** A short line fitted to its box would zoom to a house. */
	it('fits the chosen box and goes no closer than zoom 17', () => {
		expect(fit).toContain('fitBounds(bounds,')
		expect(fit).toContain('maxZoom: 17')
	})

	/** The null-map error, root-caused three times: a move before the map exists. */
	it('does nothing while the map is not built', () => {
		expect(fit).toMatch(/this\.map === null/)
	})
})

describe('what the keyboard can pick', () => {
	/** Enter takes the highlighted row or asks OpenStreetMap, never «the first match». */
	it('takes the active row only', () => {
		const pick = methodOf(omnibox, 'selectActiveResult')
		expect(pick).toContain('this.activeIndex >= 0')
		expect(omnibox).not.toMatch(/results\[0\]/)
	})
})

describe('what the arrows announce to a screen reader', () => {
	/**
	 * #213: the arrows move a highlight that focus never follows — it stays in
	 * the input — so aria-activedescendant is the only thing that tells a screen
	 * reader which row Enter will take. SearchControl set it, the input's
	 * aria-controls and every option's id; the Omnibox had kept none of the
	 * three, so «pasaje» + ArrowDown was announced as silence. That the three
	 * attributes are READ at runtime, not only present, is the browser gate's.
	 */
	it('names the list on the input, and every option in it by id', () => {
		// Gated like aria-activedescendant: the listbox is v-if'd away when the box
		// closes, and an aria-controls that names an id nothing owns is the same
		// dangling pointer #213 is about.
		expect(omnibox).toContain(':aria-controls="showDropdown ? listId : null"')
		expect(omnibox).toContain(':id="listId"')
		expect(omnibox).toMatch(/:id="`\$\{listId\}-option-\$\{index\}`"/)
	})

	it('points aria-activedescendant at the highlighted option, and nowhere once none is', () => {
		expect(omnibox).toContain(':aria-activedescendant="activeOptionId"')
		const active = methodOf(omnibox, 'activeOptionId')
		// Blur hides the list but keeps activeIndex, so a pointer into a list that
		// is no longer there must not survive: the attribute leaves, not dangles.
		expect(active).toContain('this.showDropdown')
		expect(active).toContain('this.activeIndex < 0')
		expect(active).toContain('return null')
		expect(active).toContain('return `${this.listId}-option-${this.activeIndex}`')
	})
})

describe('what the search says', () => {
	/** #62: a name can come out of an imported file, not from anyone here. */
	it('writes every name as text, never as markup', () => {
		expect(omnibox).not.toMatch(/v-html|innerHTML|insertAdjacentHTML/)
		expect(omnibox).toContain('{{ result.name }}')
		expect(omnibox).toContain('{{ result.title }}')
		expect(map).toContain('{{ found.title }}')
	})
})

describe('the controls this replaced stay gone', () => {
	it('mounts no second search on the map', () => {
		expect(map).not.toContain('SearchControl')
	})

	it('draws from «Agregar ▾» and not Geoman\'s own toolbar', () => {
		expect(map).not.toMatch(/pm\.addControls\(/)
		expect(map).toContain('pm.enableDraw(this.drawTool)')
	})
})
