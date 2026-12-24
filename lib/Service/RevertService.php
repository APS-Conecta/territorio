<?php

declare(strict_types=1);

namespace OCA\Territorio\Service;

use DateTime;
use OCA\Territorio\Db\Feature;
use OCA\Territorio\Db\FeatureMapper;
use OCA\Territorio\Db\ImportBatch;
use OCA\Territorio\Db\ImportBatchMapper;
use OCA\Territorio\Db\RevisionLog;
use OCA\Territorio\Domain\Action;
use OCA\Territorio\Domain\LocationQuality;
use OCA\Territorio\Exception\InvalidFeatureException;
use OCA\Territorio\Exception\InvalidImportException;
use OCP\AppFramework\Db\DoesNotExistException;

/**
 * Undoes one batch (ADR-0009).
 *
 * There is no snapshot and no backup feature; this is the answer to "restore
 * from backup", and catastrophic loss belongs to the Postgres backup in the
 * `APS-Conecta/gestion-aio` deployment.
 *
 * A revert is the inverse of each action the batch recorded, applied newest
 * first. Expressing it that way — rather than as a special "undo import"
 * routine — is what makes a revert revertible: the revert records its own batch,
 * its Revisions are stamped with it, and undoing THAT is the same code walking a
 * different batch.
 *
 * Nothing is undone blindly. A record touched since the batch is left exactly as
 * it is and reported, because the alternative is silently discarding whatever
 * someone did in the meantime — which is the failure a revert exists to prevent,
 * not to cause. A redraw's reassignment is derived, not a touch (#426).
 */
class RevertService {
	public function __construct(
		private ImportBatchMapper $batches,
		private RevisionLog $revisions,
		private FeatureMapper $features,
		private FeatureService $featureService,
	) {
	}

	/**
	 * @throws DoesNotExistException when there is no such batch
	 * @throws InvalidImportException when it has already been undone
	 */
	public function revert(int $batchId, ?string $actor): ImportBatch {
		$original = $this->batches->find($batchId);

		if ($this->batches->isUndone($batchId)) {
			throw new InvalidImportException('Ese lote ya está deshecho.');
		}

		// Read BEFORE the new batch exists. Once it is inserted it becomes the
		// newest revert of this one, so walking the chain from here would find
		// only itself and lose every earlier undo — leaving the guard below
		// convinced that a colleague had touched every record.
		$lineage = $this->lineage($batchId);

		$revert = new ImportBatch();
		$revert->setDatasetId($original->getDatasetId());
		$revert->setRevertsId($batchId);
		$revert->setActor($actor);
		$revert->setStartedAt(new DateTime());
		$revert->setRevisionFrom($this->revisions->current());
		$revert->setRevisionTo($this->revisions->current());
		$revert = $this->batches->insert($revert);

		// ponytail: two queries per entry, so undoing a 500-row import is about a
		// thousand round trips. Fine against one comuna; batch the newestFor()
		// lookup into a single query if a real catastro ever makes it drag.
		$counts = ['updated' => 0, 'skipped' => 0];

		try {
			$this->featureService->deferringReassignments(
				function () use ($batchId, $lineage, $revert, &$counts): void {
					$this->revisions->duringImport(
						(int)$revert->getId(),
						// This revert belongs in its own lineage. It could not be read into
						// it above — it did not exist yet — but from here on it is writing
						// Revisions, and a batch that touched one record twice would
						// otherwise undo the newer entry and then find its OWN write sitting
						// on the record, decide a colleague had been there, and skip the
						// older one. The record stayed on the map, counted as "omitido",
						// which reads as deliberately protected rather than missed.
						function () use ($batchId, $lineage, $revert, &$counts): void {
							try {
								$this->undo($batchId, [...$lineage, (int)$revert->getId()], $counts);
							} finally {
								// Inside the stamp, also on a walk that threw (L1-13, #200): the
								// sweep's writes then carry this revert's id, so the lineage
								// check takes them as its own and no «reasignación de límite»
								// batch is recorded.
								$this->featureService->flushDeferredReassignments();
							}
						},
					);
				},
			);
		} finally {
			$revert->setUpdated($counts['updated']);
			$revert->setSkipped($counts['skipped']);
			$revert->setRevisionTo($this->revisions->current());
			$this->batches->update($revert);
		}

		return $revert;
	}

	/**
	 * ponytail: the "touched since" check reads outside the transaction that then
	 * writes, so a save committing in between is not seen. The window is the few
	 * milliseconds between the two, and reverts are rare; closing it means taking
	 * the cursor lock before the check, which would hold every other writer in the
	 * app for the length of the run.
	 *
	 * @param list<int> $lineage this batch and every undo of it, read before this
	 *                           revert was recorded
	 * @param array<string, int> $counts
	 */
	private function undo(int $batchId, array $lineage, array &$counts): void {
		$entries = $this->revisions->forImport($batchId);
		// Records the batch did more to than reassign.
		$valued = [];
		foreach ($entries as $entry) {
			if (!RevisionLog::isReassignment($entry['action'], $entry['changes'])) {
				$valued[$entry['featureId']] = true;
			}
		}

		foreach ($entries as $entry) {
			// A later redraw's sweep does not protect a record from the undo
			// (#426), but it does supersede this batch's own reassignment.
			$assignment = RevisionLog::isReassignment($entry['action'], $entry['changes']);
			$newest = $this->revisions->newestFor($entry['featureId'], valuesOnly: !$assignment);

			// If anything newer touched this record, the batch is no longer the
			// last word on it and undoing would discard that newer change — unless
			// the thing that touched it was this batch's own undo, or the undo of
			// that undo. Those are the same person pressing the same button, not a
			// colleague's work to protect.
			$mine = $newest['revision'] === $entry['revision']
				|| in_array($newest['importId'], $lineage, true);

			if (!$mine) {
				// A superseded reassignment is not a record left intact when the
				// record's own entry is still to be judged.
				if ($assignment && isset($valued[$entry['featureId']])) {
					continue;
				}
				$counts['skipped']++;
				continue;
			}

			try {
				$undone = $this->inverse($entry);
			} catch (DoesNotExistException|InvalidFeatureException) {
				// One record this revert cannot put back — a Subcategory deleted
				// since, say. Left as it is and counted, rather than aborting: a
				// half-undone batch is worse than one that says what it could not
				// reach, and aborting used to leave the batch marked spent.
				$counts['skipped']++;
				continue;
			}

			$counts[$undone ? 'updated' : 'skipped']++;
		}
	}

	/**
	 * Every batch in this one's undo chain: itself, whatever undid it, whatever
	 * undid that, and so on.
	 *
	 * @return list<int>
	 */
	private function lineage(int $batchId): array {
		$chain = [$batchId];
		$next = $this->batches->findRevertOf($batchId);

		// Terminates because a revert always carries a higher id than what it
		// reverts, so the walk is strictly upwards.
		while ($next !== null) {
			$chain[] = (int)$next->getId();
			$next = $this->batches->findRevertOf((int)$next->getId());
		}

		return $chain;
	}

	/**
	 * @param array{revision: int, featureId: int, action: string, changes: ?array} $entry
	 * @return bool whether anything actually changed
	 */
	private function inverse(array $entry): bool {
		$feature = $this->features->find($entry['featureId']);

		return match (Action::from($entry['action'])) {
			// A record the batch created leaves the map, but is not destroyed —
			// ADR-0005 has no hard delete, and this is why undo can be undone.
			Action::Created, Action::Restored => $this->setRetired($feature, true),
			Action::Retired => $this->setRetired($feature, false),
			Action::Updated => $this->restoreValues($feature, $entry['changes'] ?? []),
		};
	}

	/**
	 * Retire or restore, but only if that is not already the case.
	 *
	 * FeatureService refuses to retire what is already retired precisely so
	 * history does not fill with entries describing nothing, and history is
	 * append-only (ADR-0005) so such an entry could never be tidied away. The
	 * guard above is what lets this call the service rather than duck it.
	 *
	 * Through FeatureService and NOT the mapper. The mapper writes the column;
	 * the service also reassigns everything the record covered (ADR-0008). Going
	 * straight to the mapper meant reverting an import that created a Sector or a
	 * Unidad Vecinal retired the boundary and left every Place still holding its
	 * id — pointing at something no read will resolve, so the sidebar says "sin
	 * asignar" about a record the database says is assigned. Registry-wide,
	 * silent, and the revert counted those records as successfully updated.
	 *
	 * During a revert that reassignment is collected and swept once at the end
	 * of the walk, inside the revert's batch, not once per boundary (#200).
	 */
	private function setRetired(Feature $feature, bool $retired): bool {
		if ((bool)$feature->getRetired() === $retired) {
			return false;
		}

		$id = (int)$feature->getId();
		$retired ? $this->featureService->retire($id) : $this->featureService->restore($id);

		return true;
	}

	/**
	 * Put back the values the batch overwrote.
	 *
	 * Built from the record as it stands now and then overlaid with the "from"
	 * side of the diff, so fields the batch never touched keep whatever they hold
	 * — a revert restores what the batch overwrote, and nothing else.
	 *
	 * @param array<string, array{from: mixed, to: mixed}> $changes
	 */
	private function restoreValues(Feature $feature, array $changes): bool {
		if ($changes === []) {
			// An update that changed nothing visible — a refreshed official value,
			// say. There is nothing to put back, and counting it as undone would
			// overstate what the revert did.
			return false;
		}

		// A reassignment sweep's entry: the record's own geometry never moved —
		// the boundary did — so there is nothing to re-derive from and the
		// recorded assignment is a fact about where the boundary USED to run.
		// Writing it back through the write door puts it in history like every
		// other undo; writing it through apply() would re-derive it from the
		// geometry, which is the new boundary's answer, not the old one's.
		if (RevisionLog::isAssignmentOnly($changes)) {
			return $this->restoreAssignment($feature, $changes);
		}

		$values = $feature->comparable();
		foreach ($changes as $field => $change) {
			$values[$field] = $change['from'];
		}

		// Stewardship is restored separately, only when this revision changed it.
		// The remaining omitted keys are deliberate:
		// sectorId/unidadVecinalId are DERIVED from geometry at the write door (ADR-0008), so
		// restoring geometry restores them, and writing them here would fight that; colour and
		// limit are never carried by ImportService::input(), so no import can have changed them
		// and a revert has nothing of its own to put back.
		// Only what the batch changed: a former Sector's kept figures, passed back, would be refused.
		$population = [];
		foreach (['population', 'populationDate'] as $field) {
			if (array_key_exists($field, $changes)) {
				$population[$field] = $changes[$field]['from'];
			}
		}

		$this->featureService->revertTo((int)$feature->getId(), [
			'name' => $values['name'],
			'subcategoryId' => $values['subcategoryId'],
			// Stored as GeoJSON text; the service takes it decoded.
			'geometry' => $values['geometry'] === null
				? null
				: json_decode((string)$values['geometry'], true),
			'locationQuality' => $values['locationQuality'] === LocationQuality::Absent->value
				? null
				: $values['locationQuality'],
			'address' => $values['address'],
			'phone' => $values['phone'],
			'email' => $values['email'],
			'contactPerson' => $values['contactPerson'],
			'contactRole' => $values['contactRole'],
			'openingHours' => $values['openingHours'],
			'notes' => $values['notes'],
			'sourceRef' => $values['sourceRef'],
		] + $population, $changes['overridden']['from'] ?? null);

		return true;
	}

	/**
	 * Put back the stored assignment a reassignment sweep overwrote (L1-16).
	 *
	 * sectorId/unidadVecinalId are derived at the write door (ADR-0008) — which
	 * is exactly why the normal path cannot undo a sweep: restoring geometry
	 * restores the assignment, but a sweep's entry changed NO geometry. The
	 * "from" side of its diff is the pre-sweep assignment, a recorded fact, and
	 * this writes it back as one: straight through the mapper, one Revision,
	 * stamped with the revert's own batch because it runs inside duringImport.
	 *
	 * @param array<string, array{from: mixed, to: mixed}> $changes
	 */
	private function restoreAssignment(Feature $feature, array $changes): bool {
		if (array_key_exists('sectorId', $changes)) {
			$feature->setSectorId($changes['sectorId']['from']);
		}
		if (array_key_exists('unidadVecinalId', $changes)) {
			$feature->setUnidadVecinalId($changes['unidadVecinalId']['from']);
		}

		$this->features->update($feature);

		return true;
	}
}
