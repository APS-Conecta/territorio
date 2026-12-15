/**
 * The View's last extent (CONTEXT.md "View"): the centre and zoom a person left the
 * map on, kept in this browser under their Nextcloud user id, so two people on one
 * browser each reopen on their own. A stored extent that cannot be read is ignored,
 * and so is a browser that refuses storage: the map opens on `initialView`.
 */

// One key per user, from the `data-user` Nextcloud writes on the page's head.
const key = () => `territorio.lastExtent.${document.head.dataset.user}`

/**
 * The last extent this user left, or null.
 *
 * @return {{center: number[], zoom: number}|null}
 */
export function readLastExtent() {
	try {
		const { lat, lng, zoom } = JSON.parse(localStorage.getItem(key()))
		return [lat, lng, zoom].every(Number.isFinite) ? { center: [lat, lng], zoom } : null
	} catch {
		// Nothing stored (JSON.parse(null) is null), not JSON, or storage refused.
		return null
	}
}

/**
 * Keep the extent this user's map shows now.
 *
 * @param {object} map the Leaflet map
 */
export function keepLastExtent(map) {
	const { lat, lng } = map.getCenter()
	try {
		localStorage.setItem(key(), JSON.stringify({ lat, lng, zoom: map.getZoom() }))
	} catch {
		// Storage refused or full: the next visit opens on initialView.
	}
}
