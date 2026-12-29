// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

import { describe, expect, it } from 'vitest'
import { measureLine, numberText, populationLine } from '../../src/measure.js'

/**
 * «Medir»'s line on known geometry: a nautical mile is 1852 m, one minute of
 * arc along a meridian or the equator. Each figure holds to 1 %, the ticket's
 * tolerance, and each unit is checked on both sides of its switch.
 */
const MINUTE = 1 / 60
const NAUTICAL_MILE_M = 1852

const feature = (type, coordinates) => ({ type: 'Feature', properties: {}, geometry: { type, coordinates } })

/**
 * The figure after `label` in `units`, in the smallest of them, read as es-CL
 * writes it (dot between thousands, comma before decimals); null without one.
 *
 * @param {string} text the line
 * @param {string} label «Distancia» or «Área»
 * @param {object} units the size of each unit the figure may take
 * @return {number|null} the figure
 */
function figure(text, label, units) {
	const found = text.match(new RegExp(`${label}: ([\\d.]+(?:,\\d+)?) (${Object.keys(units).join('|')})(?!\\S)`))
	return found === null ? null : Number(found[1].replaceAll('.', '').replace(',', '.')) * units[found[2]]
}

const expectWithin1Percent = (got, expected) => expect(Math.abs(got - expected)).toBeLessThanOrEqual(expected / 100)

describe('measureLine', () => {
	it('asks for a click before the first one', () => {
		expect(measureLine(null)).toBe('Haz clic en el mapa para medir.')
	})

	it.each([
		['m', MINUTE / 2, { m: 1 }],
		['m', MINUTE * 995 / NAUTICAL_MILE_M, { m: 1 }],
		['km', MINUTE * 1005 / NAUTICAL_MILE_M, { km: 1000 }],
		['km', MINUTE, { km: 1000 }],
	])('gives an open line\'s distance in %s, and no area', (_, degrees, unit) => {
		const text = measureLine(feature('LineString', [[-70.5, -33.5], [-70.5, -33.5 + degrees]]))
		expectWithin1Percent(figure(text, 'Distancia', unit), NAUTICAL_MILE_M * degrees / MINUTE)
		expect(text).not.toContain('Área')
	})

	it.each([
		['m²', MINUTE / 20, { 'm²': 1 }],
		['m²', MINUTE * Math.sqrt(9950) / NAUTICAL_MILE_M, { 'm²': 1 }],
		['ha', MINUTE * Math.sqrt(10050) / NAUTICAL_MILE_M, { ha: 10000 }],
		['ha', MINUTE / 2, { ha: 10000 }],
	])('gives a closed square\'s area in %s', (_, degrees, unit) => {
		const ring = [[0, 0], [degrees, 0], [degrees, degrees], [0, degrees], [0, 0]]
		const text = measureLine(feature('Polygon', [ring]))
		expectWithin1Percent(figure(text, 'Área', unit), (NAUTICAL_MILE_M * degrees / MINUTE) ** 2)
		expectWithin1Percent(figure(text, 'Distancia', { m: 1, km: 1000 }), 4 * NAUTICAL_MILE_M * degrees / MINUTE)
	})
})

describe('populationLine', () => {
	it('says the count and the date, and nothing without a count', () => {
		expect(populationLine(12430, '2026-08-31')).toBe('12.430 personas inscritas · al 31-08-2026')
		expect(populationLine(1, null)).toBe('1 persona inscrita')
		expect(populationLine(0, '')).toBe('0 personas inscritas')
		expect(populationLine('', '2026-08-31')).toBe('')
		expect(populationLine(null, null)).toBe('')
	})
})

describe('numberText', () => {
	it('writes a number as Chile does, with the decimals asked for, and «—» for none', () => {
		expect(numberText(4200)).toBe('4.200')
		expect(numberText(0)).toBe('0')
		expect(numberText(2, 1)).toBe('2,0')
		expect(numberText(1.667, 1)).toBe('1,7')
		expect(numberText(null, 1)).toBe('—')
	})
})
