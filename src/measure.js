// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * The sizes the map and the record show: the one line «Medir» shows (#322), the
 * running distance while the map is clicked and the area once the ring is
 * closed, and a Route's length or a Zone's surface while drawing and once drawn
 * (#319). Measured in the browser only; nothing here reaches the server. Also a
 * Sector population, as its record says it (#320), and the numbers of Análisis's
 * table of Sectores (#473).
 */

import area from '@turf/area'
import length from '@turf/length'

const number = new Intl.NumberFormat('es-CL', { maximumFractionDigits: 2 })

/**
 * A quantity in its small unit below `step`, else in its large one.
 *
 * @param {number} value in the small unit
 * @param {number} step small units in one large unit
 * @param {string} small the small unit's symbol
 * @param {string} large the large unit's symbol
 * @return {string} e.g. «850 m» or «1,25 km»
 */
function quantity(value, step, small, large) {
	const rounded = Math.round(value)
	return rounded < step ? `${number.format(rounded)} ${small}` : `${number.format(value / step)} ${large}`
}

const distance = (geojson) => quantity(length(geojson, { units: 'meters' }), 1000, 'm', 'km')
const surface = (geojson) => quantity(area(geojson), 10000, 'm²', 'ha')

/**
 * @param {{type: string}} geometry a Feature's GeoJSON geometry
 * @return {{label: string, text: string}|null} a Route's length or a Zone's surface; null for anything else
 */
export function sizeOf(geometry) {
	if (geometry.type.endsWith('LineString')) {
		return { label: 'Longitud', text: distance(geometry) }
	}
	return geometry.type.endsWith('Polygon') ? { label: 'Superficie', text: surface(geometry) } : null
}

/**
 * @param {{type: string}} geometry a Feature's GeoJSON geometry
 * @return {string} its size as one line, «Longitud: 1,25 km»; '' for anything without one
 */
export function sizeLine(geometry) {
	const size = sizeOf(geometry)
	return size === null ? '' : `${size.label}: ${size.text}`
}

/**
 * @param {string} tool the Geoman tool: 'Line' or 'Polygon'
 * @return {number} the points it takes to finish the drawing
 */
export function pointsNeeded(tool) {
	return tool === 'Polygon' ? 3 : 2
}

/**
 * @param {object|null} measured Geoman's working line as GeoJSON; null before the first point
 * @param {string} tool the Geoman tool: 'Line' or 'Polygon'
 * @return {string} the hint bar's line while drawing
 */
export function drawingLine(measured, tool) {
	const points = measured?.geometry.coordinates ?? []
	if (points.length < pointsNeeded(tool)) {
		return 'Haz clic en el mapa para dibujar.'
	}
	return sizeLine(tool === 'Polygon' ? { type: 'Polygon', coordinates: [[...points, points[0]]] } : measured.geometry)
}

/**
 * @param {object|null} measured Leaflet's GeoJSON of the clicks: a LineString
 *   while open, a Polygon once closed; null before the first click
 * @return {string} the line «Medir» shows
 */
export function measureLine(measured) {
	if (measured === null) {
		return 'Haz clic en el mapa para medir.'
	}
	const line = `Distancia: ${distance(measured)}`
	if (measured.geometry.type !== 'Polygon') {
		return line
	}
	return `${line} · Área: ${surface(measured)}`
}

/**
 * A Sector population as one line, «12.430 personas inscritas · al 31-08-2026», or
 * '' where no count is recorded (#320).
 *
 * @param {number|string|null|undefined} population the registered people
 * @param {string|null|undefined} date the count's date, AAAA-MM-DD
 * @return {string}
 */
export function populationLine(population, date) {
	if (population === null || population === undefined || population === '') {
		return ''
	}
	const count = Number(population)
	const people = `${number.format(count)} ${count === 1 ? 'persona inscrita' : 'personas inscritas'}`
	return date ? `${people} · al ${date.split('-').reverse().join('-')}` : people
}

/**
 * A number as the table of Sectores shows it (#473).
 *
 * @param {number|null} value null where there is none to show
 * @param {number} decimals how many, always written
 * @return {string} e.g. «4.200» or «0,7»; «—» for null
 */
export function numberText(value, decimals = 0) {
	return value === null ? '—' : value.toLocaleString('es-CL', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
}
