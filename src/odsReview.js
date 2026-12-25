/**
 * Revising one row must not undo the choices already made about other rows.
 *
 * @param preview
 * @param previousPreview
 * @param previousDecisions
 */
export function decisionsForPreview(preview, previousPreview = null, previousDecisions = []) {
	if (!previousPreview) {
		return preview.rows.filter((row) => row.status !== 'invalid').map((row) => ({ row: row.row, clear: [] }))
	}

	const previousRows = new Map(previousPreview.rows.map((row) => [row.row, row]))
	const revisedRows = new Map(preview.rows.map((row) => [row.row, row]))
	return previousDecisions.filter((decision) => {
		const before = previousRows.get(decision.row)
		const after = revisedRows.get(decision.row)
		return before && after && after.status !== 'invalid' && reviewContent(before) === reviewContent(after)
	}).map((decision) => ({ ...decision, clear: [...decision.clear] }))
}

/**
 * The classifications the review offers a row: Sector for one that updates an exported Sector,
 * the others for any other row. The server refuses a change to or from Sector (ADR-0024).
 *
 * @param preview
 * @param row
 */
export function classificationsFor(preview, row) {
	return preview.classifications.filter((choice) => choice.sector === row.sector)
}

/**
 *
 * @param row
 */
function reviewContent(row) {
	return JSON.stringify([row.id, row.status, row.input, row.changes, row.errors])
}
