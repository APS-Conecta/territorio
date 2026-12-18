/**
 * The shared JS text rules (L0-03/L0-04): one fold, one Spanish text
 * order, one match, one retired-list doctrine — accessor-parameterized the
 * way epidemiologia's useFilters parameterizes, so domain predicates
 * compose on top.
 *
 * Vendored into each app's src/aps/ by `make aps-sync`; the corpus beside it
 * (fold-corpus.json) is folded identically by the PHP suite and by every
 * app's js suite — the cross-language contract.
 *
 * @param value
 */
export function fold(value) {
	return String(value ?? '')
		.normalize('NFD')
		.replace(/\p{Mn}/gu, '')
		.toLowerCase()
}

/**
 * Two texts in the order a Spanish reader expects: «Ñuñoa» after «Norte»,
 * "Sector 2" before "Sector 10", accents and case ignored as `fold`
 * ignores them — except that «ñ» stays its own letter, so «nunoa» sorts
 * before «Ñuñoa» where `fold` calls them equal. One collator built at
 * module load, never one per comparison.
 */
export const compareText = new Intl.Collator('es', { numeric: true, sensitivity: 'base' }).compare

/**
 * Whether a record answers to what someone typed: substring over folded
 * text, no ranking. Callers resolve their record's fields (including any
 * label looked up through an index) into the strings compared here.
 *
 * @param query
 * @param fields
 */
export function textMatches(query, fields) {
	const needle = fold(query).trim()
	if (needle === '') {
		return true
	}

	return fields.some((field) => fold(field).includes(needle))
}

/**
 * What a list shows: the narrowed live set, or the retired recovery screen.
 *
 * The retired list deliberately ignores the browsing filter — it is the
 * recovery screen (farmacia#ADR-0002), and a highlighted lens there would
 * advertise a narrowing that never happened. The search DOES reach it: a
 * query is someone saying out loud what they are looking for, and ignoring
 * it would overrule an explicit instruction. Stated once here; the caller's
 * domain filters pass their own narrowing and matching as callbacks.
 *
 * @param root0
 * @param root0.live
 * @param root0.retired
 * @param root0.showRetired
 * @param root0.filterLive
 * @param root0.matchesOf
 */
export function listFor({ live, retired, showRetired, filterLive, matchesOf }) {
	if (!showRetired) {
		return filterLive(live)
	}

	return retired.filter(matchesOf)
}
