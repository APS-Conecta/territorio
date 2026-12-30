/**
 * The moment, in the reader's own locale rather than an ISO string.
 *
 * @param {?string} moment an instant as the API sends it, with its UTC offset
 * @return {string} the local date and time, or nothing for a moment never recorded
 */
export function when(moment) {
	return moment === null ? '' : new Date(moment).toLocaleString()
}

/**
 * Who made a change and when, as Historial and the card's «Último cambio» say it.
 *
 * @param {{actor: ?string, changedAt: string}} entry a Revision as the history serves it
 * @return {string}
 */
export function byWhom(entry) {
	return `${entry.actor || 'el sistema'} · ${when(entry.changedAt)}`
}
