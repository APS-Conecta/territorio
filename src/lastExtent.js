/**
 * The View's last extent (CONTEXT.md "View"): the centre and zoom a person left the
 * map on, kept in this browser under their Nextcloud user id, so two people on one
 * browser each reopen on their own. A stored extent that cannot be read is ignored,
 * and so is a browser that refuses storage. The server keeps it too: the newer opens the map.
 */
import { loadState } from '@nextcloud/initial-state'
import { generateUrl } from '@nextcloud/router'

// One key per user, from the `data-user` Nextcloud writes on the page's head.
const key = () => `territorio.lastExtent.${document.head.dataset.user}`
// `at`, when an extent was left, runs on the server's clock: two computers' extents compare.
const ahead = loadState('territorio', 'now') - Date.now()
let timer, unsent
/** Send what was not sent yet. Not axios: `keepalive` outlives the page. A failed write says nothing. */
function send() {
	if (unsent) {
		const headers = { 'Content-Type': 'application/json', requesttoken: document.head.dataset.requesttoken }
		fetch(generateUrl('/apps/territorio/last-extent'), { method: 'PUT', keepalive: true, headers, body: unsent }).catch(() => {})
		unsent = null
	}
}
// On a sign-out the page hides after the session ends; `beforeunload` comes before.
window.addEventListener('beforeunload', send)
document.addEventListener('visibilitychange', send)

/**
 * The last extent this user left, or null.
 */
export function readLastExtent() {
	const served = loadState('territorio', 'lastExtent', null)
	try {
		const copy = JSON.parse(localStorage.getItem(key()))
		return copy.at > (served?.at ?? 0) ? copy : served
	} catch {
		// Nothing stored (JSON.parse(null) is null), not JSON, or storage refused.
		return served
	}
}

/**
 * Keep the extent this user's map shows now.
 *
 * @param {object} map the Leaflet map
 */
export function keepLastExtent(map) {
	const { lat, lng } = map.getCenter()
	unsent = JSON.stringify({ lat, lng, zoom: map.getZoom(), at: Date.now() + ahead })
	clearTimeout(timer)
	timer = setTimeout(send, 3000)
	try {
		localStorage.setItem(key(), unsent)
	} catch {
		// Storage refused or full: the server's extent opens the map.
	}
}
