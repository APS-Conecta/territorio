// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'

/**
 * How the app waits (#453): aps-common's Spinner, and busy buttons that keep their label.
 *
 * Source text, for the reason sidebar.test.js gives. That the spinner is on screen, at its
 * size, and that the button takes no click is tools/browser-check.py's waits_show_the_spinner.
 */
// fileURLToPath, not .pathname: see imports.test.js.
const SRC = fileURLToPath(new URL('../../src/components/', import.meta.url))
const read = (name) => readFileSync(`${SRC}${name}.vue`, 'utf8')

/**
 * The NcButton of `component` that holds `marker`, from its opening tag to its closing one.
 *
 * @param component
 * @param marker
 */
function buttonWith(component, marker) {
	const button = read(component).match(/<NcButton[\s\S]*?<\/NcButton>/g).find((markup) => markup.includes(marker))
	expect(button, `${component}.vue has no NcButton with ${marker}`).toBeDefined()
	return button
}

describe('a busy button', () => {
	it.each([
		['FeatureDetail', 'type="submit"', 'saving', /:disabled="saving"/, /<\/template>\s*Guardar\s*<\/NcButton>/],
		['ImportDialog', 'Confirmar importación', 'working', /:disabled="preview \? !canCommit : !canImport"/, /\{\{ preview \? 'Confirmar importación' : isOds \? 'Revisar planilla' : 'Importar' \}\}/],
	])('of %s keeps its label, disabled, with the shared spinner as its icon', (component, marker, flag, disabled, label) => {
		const button = buttonWith(component, marker)

		expect(button).toMatch(disabled)
		expect(button).toMatch(label)
		expect(button).toMatch(new RegExp(`<template v-if="${flag}" #icon>\\s*<Spinner inButton />\\s*</template>`))
		expect(read(component)).toContain('import { Spinner } from \'../aps/spinner.js\'')
	})

	/** Nothing is confirmed while a request is out: both conditions start with it. */
	it('of ImportDialog is disabled by the same flag that shows its spinner', () => {
		expect(read('ImportDialog')).toMatch(/canCommit\(\) \{\s*return !this\.working &&/)
		expect(read('ImportDialog')).toMatch(/canImport\(\) \{\s*return !this\.working &&/)
	})

	/** NcDialog's own button draws the 20 px spinner while its callback's promise is pending. */
	it('of ExportDialog keeps its label, disabled, and hands NcDialog the promise it waits for', () => {
		expect(read('ExportDialog')).toContain('{ label: \'Exportar\', variant: \'primary\', disabled: this.working || this.count === 0, callback: () => this.send() }')
	})
})

describe('the wait for the streets', () => {
	it('is the shared spinner, named by what it waits for, where the search says why it has no list', () => {
		const omnibox = read('OmniboxControl')

		expect(omnibox).toMatch(/role="status">\s*<Spinner v-if="streetsLoading && noResults" label="Cargando las calles…" \/>\s*<template v-else>\s*\{\{ status \}\}/)
		expect(omnibox).toContain('import { Spinner } from \'../aps/spinner.js\'')
	})
})
