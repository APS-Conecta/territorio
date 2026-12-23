// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later
/**
 * The month half of the dates the apps share: one table of Spanish month
 * names and the one way a 'YYYY-MM' month becomes the text a person reads.
 * Copied into each app's src/aps/ by `make aps-sync`, like the rest of js/.
 */

/**
 * The twelve months as the product says them, in calendar order.
 */
export const MONTHS = [
	'enero',
	'febrero',
	'marzo',
	'abril',
	'mayo',
	'junio',
	'julio',
	'agosto',
	'septiembre',
	'octubre',
	'noviembre',
	'diciembre',
]

/**
 * A 'YYYY-MM' month as the person reads it: «julio de 2026». Spanish
 * whatever the locale, because the product is; anything that is not a
 * month is '' and never a made-up name.
 *
 * @param yearMonth
 */
export function monthName(yearMonth) {
	const match = /^(\d{4})-(0[1-9]|1[0-2])$/.exec(String(yearMonth ?? ''))
	if (match === null) {
		return ''
	}

	return `${MONTHS[Number(match[2]) - 1]} de ${match[1]}`
}

// drift for the APS sync test (#393)
