import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { fold } from '../../src/filters.js'
import { DIVISIONS_SLUG } from '../../src/taxonomy.js'

/**
 * The cross-stack twins: rules that exist on both sides of the HTTP boundary
 * because each side needs them where it stands (L5-02).
 *
 *  - `fold`: the browser folds what somebody typed (the Registry search, the
 *    street search) and the server folds Boundary feature names (`BoundaryService::names()`,
 *    `Text::fold`) — two sources disagreeing about an accent are
 *    not describing two places, and both sides must keep agreeing about it.
 *
 * Until now the twins were held together by comments. Comments drift
 * silently; these tests fail loudly. Like `pins.test.js` and
 * `glyphs.test.js`, they read the PHP source and build assertions out of what
 * they find there — a rewrite on either side breaks the tripwire and names
 * the twin. Brittle-on-reformat is the price of loud failure (the
 * `glyphs.test.js` doctrine), and the failure messages say which side moved.
 */

// fileURLToPath, not .pathname: the repo lives under a directory with a space
// in its name, and .pathname hands back the %20 still escaped. (pins.test.js)
const ROOT = fileURLToPath(new URL('../../', import.meta.url))

describe('fold (filters.js) against Text::fold (the Boundary feature names)', () => {
	it('folds the names both stacks must agree about', () => {
		// The spellings the two folds exist to survive — an accent, a case, a
		// tilde nobody typed.
		expect(fold('Jardín Infantil Rayún')).toBe('jardin infantil rayun')
		expect(fold('JARDIN INFANTIL RAYUN')).toBe('jardin infantil rayun')
		expect(fold('CESFAM Bellavista')).toBe('cesfam bellavista')
		expect(fold('Peñaflor')).toBe('penaflor')
	})

	it('folds a field that is not there into the empty string', () => {
		// The `?? ''` half of the rule: a field the record does not carry
		// folds to the empty string, not to "undefined" or "null".
		expect(fold(null)).toBe('')
		expect(fold(undefined)).toBe('')
	})

	it('keeps the one documented asymmetry the comments promise', () => {
		// The server's fold collapses runs of whitespace — "the one thing
		// this adds", because "Cesfam  Bellavista" out of a CSV column is a
		// spelling difference too. The browser folds and trims but never
		// collapses, so the search's needle keeps its internal spacing.
		// Pinned as-is: "fixing" one side without the other is a decision,
		// not a drive-by.
		expect(fold('Cesfam  Bellavista')).toBe('cesfam  bellavista')
	})

	it('still folds the way the server folds', () => {
		// The server fold lives in aps-common, so the tripwire reads the
		// committed copy of the package the app ships.
		const php = readFileSync(`${ROOT}vendor/aps/common/src/Text.php`, 'utf8')

		// Tripwires, not proofs: the PHP fold is decompose (FORM_D) → strip
		// combining marks (\p{Mn}) → lower-case — the same three steps as the
		// JS NFD → \p{Diacritic} → toLowerCase. A rewrite over there that
		// changes any step breaks this test and names the twin before the
		// browser and the server silently disagree. The null-guard
		// doctrine from glyphs.test.js applies: a rename or reformat that
		// leaves these unmatched stops this file from being about the server
		// and says so.
		expect(php, 'the server stopped decomposing before stripping marks')
			.toMatch(/Normalizer::FORM_D/)
		expect(php, 'the server stopped stripping combining marks')
			.toMatch(/preg_replace\('\/\\p\{Mn\}\/u'/)
		expect(php, 'the server stopped lower-casing')
			.toMatch(/mb_strtolower/)
	})
})

describe('taxonomy.js slug constants against EnsureSeedData.php', () => {
	const seed = readFileSync(`${ROOT}lib/Migration/EnsureSeedData.php`, 'utf8')
	const php = (name) => seed.match(new RegExp(`const ${name} = '([^']+)'`))?.[1]
	const phpFallback = seed.match(/FALLBACK = \['category' => '([^']+)', 'subcategory' => '([^']+)'\]/)

	it('pins DIVISIONS_SLUG and the division subcategory slugs', () => {
		expect(php('DIVISIONS_SLUG')).toBe(DIVISIONS_SLUG)
		expect(seed).toContain('\'sector\' =>')
		expect(seed).toContain('\'unidad_vecinal\' =>')
	})

	it('pins FALLBACK: a PHP rename of the category slug breaks the js source that assumes it', () => {
		const taxonomySource = readFileSync(`${ROOT}src/taxonomy.js`, 'utf8')
		expect(taxonomySource).toContain(`'${phpFallback[1]}'`)
		// The subcategory half ('otro') has no JS twin — defaultSubcategoryId
		// resolves the first subcategory dynamically — so the pin is the PHP
		// pair's presence, asserted above by the regex that captured it.
		expect(phpFallback).not.toBeNull()
	})
})

describe('the js slug constants against the seed that names them', () => {
	/**
	 * Phase 2's twins entry pinned the SEED side (DIVISIONS_SLUG, the FALLBACK
	 * pair — L1-27). What no pin held is the other half: taxonomy.js's OWN
	 * constant declarations. 'sector' and 'unidad_vecinal' are not consts in
	 * EnsureSeedData.php — they are values inside the DIVISIONS array's
	 * subcategories — so the honest pin reads the array's keys out of the seed
	 * and asserts the js declarations spell the same slugs.
	 */
	function seedDivisionSlugs() {
		const php = readFileSync(`${ROOT}lib/Migration/EnsureSeedData.php`, 'utf8')
		const divisions = php.match(/const DIVISIONS_SLUG = '([^']+)'/)
		expect(divisions, 'DIVISIONS_SLUG could not be read from EnsureSeedData').not.toBeNull()
		// The two subcategory keys under the divisions Category: 'sector' and
		// 'unidad_vecinal', read out of the DIVISIONS const's own array shape.
		const block = php.slice(php.indexOf('const DIVISIONS'))
		const slugs = [...block.matchAll(/'(sector|unidad_vecinal)'\s*=>/g)].map((match) => match[1])
		expect(slugs, 'the division subcategory slugs could not be read').toHaveLength(2)

		return { divisions: divisions[1], slugs }
	}

	it('declares the same division slugs the seed names', () => {
		const { divisions, slugs } = seedDivisionSlugs()
		const taxonomy = readFileSync(`${ROOT}src/taxonomy.js`, 'utf8')

		// By their own declarations, not a copy here: a PHP-side rename breaks
		// the `toContain` before isSectorSubcategory breaks silently everywhere.
		expect(taxonomy).toContain(`const DIVISIONS_SLUG = '${divisions}'`)
		expect(taxonomy).toContain(`export const SECTOR_SLUG = '${slugs[0]}'`)
		expect(taxonomy).toContain(`export const UNIDAD_VECINAL_SLUG = '${slugs[1]}'`)
	})
})
