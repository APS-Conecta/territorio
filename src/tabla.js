/**
 * The Tabla: the Registry read record by record, across its fields (#105).
 *
 * The map answers "where", the Datos list answers "what is there" one card at a
 * time, and Análisis answers "how many". None of them lets somebody read the
 * catastro down a column, which is what checking a municipal list against this
 * one actually looks like.
 *
 * It is handed every live record, or the selection brought from Análisis, and
 * narrows them by its own search and Sector list alone (`narrow()`), never by
 * what Mapa hides, picks or types. The two
 * rules are `filters.js`'s, so a Sector picked on either screen is the same one.
 *
 * Pure, and a module rather than component methods, for the reason a11y.js is a
 * module: vitest runs in node and loads no component, so logic left inside a
 * `.vue` file has the browser gate as its only proof.
 */

import { compareText } from './aps/filters.js'
import { nameOf } from './boundaries.js'
import { inSector, matches } from './filters.js'

/**
 * What the stored `locationQuality` is called on screen (`LocationQuality` in
 * PHP).
 *
 * Here rather than a fourth copy: FeatureHistory had the only full one and reads
 * this now. FeatureDetail keeps a list of its own on purpose — that one is the
 * two values a person may CHOOSE, and `sin_coordenada` is derived from having no
 * geometry and must never appear in a picker.
 */
export const QUALITY_LABELS = {
	exacta: 'Exacta',
	aproximada: 'Aproximada',
	sin_coordenada: 'Sin coordenada',
}

/**
 * The columns, in the order they are drawn, and the only place their labels
 * live — the header row, the show/hide checkboxes and the cells of every row all
 * read this one list.
 *
 * `Persona de contacto` sits where FeatureDetail offers the field, after
 * «Correo» — reading down the table meets the fields in the order the form
 * shows them.
 *
 * `Revisión` and not a «fecha de modificación»: a Feature carries no timestamp
 * to the client, only its integer revision. The date lives in the revision log,
 * one request per row, and is its own issue.
 */
export const COLUMNS = [
	{ key: 'name', label: 'Nombre' },
	{ key: 'category', label: 'Categoría' },
	{ key: 'subcategory', label: 'Subcategoría' },
	{ key: 'sector', label: 'Sector' },
	{ key: 'unidadVecinal', label: 'Unidad Vecinal' },
	{ key: 'address', label: 'Dirección' },
	{ key: 'phone', label: 'Teléfono' },
	{ key: 'email', label: 'Correo' },
	{ key: 'contactPerson', label: 'Persona de contacto' },
	{ key: 'quality', label: 'Exactitud' },
	{ key: 'revision', label: 'Revisión' },
]

/**
 * An absent field is an empty cell, never the string "null".
 *
 * @param value
 */
const text = (value) => (value === null || value === undefined ? '' : String(value))

/**
 * What the Tabla's own search and Sector list leave, in Registry order.
 *
 * @param {Array} features every live record, or the selection brought from Análisis
 * @param {{ query: string, sectorId: string }} view what was typed and chosen on the Tabla
 * @param {Map} subcategories the index from `indexSubcategories()`
 */
export function narrow(features, { query, sectorId }, subcategories) {
	return features.filter((feature) => inSector(feature, sectorId) && matches(feature, query, subcategories))
}

/**
 * The Features as rows of text, ready to draw and ready to sort.
 *
 * Text, because the criterion is that Sector, Unidad Vecinal, Categoría and
 * Subcategoría render as names and never as ids — and because sorting the
 * resolved value is the only sort that matches what a person sees. Ordering the
 * Sector column by the stored id would order it by which boundary happened to be
 * imported first: invisible, and wrong in a way nobody on screen could catch.
 *
 * @param {Array} features what `narrow()` left, in Registry order
 * @param {Map} subcategories the index from `indexSubcategories()`
 * @param {Array} boundaries the Sectores and Unidades Vecinales the app holds
 * @return {Array} one `{ id, cells }` per Feature
 */
export function rowsFor(features, subcategories, boundaries) {
	return features.map((feature) => {
		const subcategory = subcategories.get(feature.subcategoryId)

		return {
			// The Feature's own id: a click on the row opens that record, through
			// the same `select` every other surface emits.
			id: feature.id,
			cells: {
				name: text(feature.name),
				// A Subcategory the taxonomy no longer has is a broken reference,
				// and FeatureList's rule holds here: it must not read «Sin
				// clasificar», which is a real seeded Category — saying so would
				// make a pointer at nothing look like a record somebody correctly
				// left undecided. One missing id breaks both columns, so the
				// sentence is said once, in the first of them, rather than twice in
				// every row.
				category: subcategory?.categoryLabel ?? 'Clasificación desconocida',
				subcategory: subcategory?.subcategoryLabel ?? '',
				sector: nameOf(boundaries, feature.sectorId),
				unidadVecinal: nameOf(boundaries, feature.unidadVecinalId),
				address: text(feature.address),
				phone: text(feature.phone),
				email: text(feature.email),
				contactPerson: text(feature.contactPerson),
				quality: QUALITY_LABELS[feature.locationQuality] ?? '',
				revision: text(feature.revision),
			},
		}
	})
}

/**
 * The rows in the order a clicked header asks for.
 *
 * Pure and returning a new array: the component re-derives this from the
 * `features` prop on every change, and sorting the prop's own array in place would
 * reorder the set the map and Análisis read.
 *
 * aps-common's `compareText` rather than `<`: «Ñuñoa» sorts after «Norte»,
 * "Sector 2" before "Sector 10" (a clinic names its sectores "words, numbers or
 * colours", CONTEXT.md), accents and case ignored.
 *
 * @param {Array} rows what `rowsFor()` built
 * @param {string} key which column's cell to compare
 * @param {boolean} ascending first click ascending, the next one descending
 * @return {Array} a new array, sorted
 */
export function sortRows(rows, key, ascending) {
	const direction = ascending ? 1 : -1

	return [...rows].sort((a, b) => {
		const left = a.cells[key]
		const right = b.cells[key]

		if (left === right) {
			// Stable, so records that tie keep the order the Registry gave them.
			return 0
		}

		// Empty cells sink whichever way the column points. Most of these columns
		// are empty on most records — a catastro carries few telephone numbers —
		// so a descending sort that opens on forty blank rows tells nobody
		// anything, and a person clicking «Teléfono» is asking to see the numbers.
		if (left === '') {
			return 1
		}
		if (right === '') {
			return -1
		}

		return direction * compareText(left, right)
	})
}
