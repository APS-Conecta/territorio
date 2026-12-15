// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * The one line «Medir» shows (#322): the running distance while the map is
 * clicked, and the area once the ring is closed. Measured in the browser
 * only; nothing here reaches the server.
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

/**
 * @param {object|null} measured Leaflet's GeoJSON of the clicks: a LineString
 *   while open, a Polygon once closed; null before the first click
 * @return {string} the line «Medir» shows
 */
export function measureLine(measured) {
	if (measured === null) {
		return 'Haz clic en el mapa para medir.'
	}
	const distance = `Distancia: ${quantity(length(measured, { units: 'meters' }), 1000, 'm', 'km')}`
	if (measured.geometry.type !== 'Polygon') {
		return distance
	}
	return `${distance} · Área: ${quantity(area(measured), 10000, 'm²', 'ha')}`
}
