<?php

declare(strict_types=1);

namespace OCA\Territorio\Tests\Integration;

use BadFunctionCallException;
use OC\DB\Connection;
use OC\DB\SchemaWrapper;
use OC\Repair\Events\RepairStepEvent;
use OCA\Territorio\Db\FeatureMapper;
use OCA\Territorio\Db\RevisionLog;
use OCA\Territorio\Db\SubcategoryMapper;
use OCA\Territorio\Domain\Action;
use OCA\Territorio\Exception\InvalidFeatureException;
use OCA\Territorio\Service\FeatureService;
use OCP\App\IAppManager;
use OCP\EventDispatcher\IEventDispatcher;
use OCP\IDBConnection;
use OCP\Server;

/**
 * Retirement and history (ADR-0005).
 *
 * The point of retiring rather than deleting is that nothing a person did is
 * ever destroyed, so these tests care most about what SURVIVES: the record, its
 * history, and the ability to bring it back unchanged.
 */
final class RetirementTest extends IntegrationTestCase {
	private FeatureService $service;
	private FeatureMapper $features;
	private RevisionLog $revisions;

	protected function setUp(): void {
		$this->service = Server::get(FeatureService::class);
		$this->features = Server::get(FeatureMapper::class);
		$this->revisions = Server::get(RevisionLog::class);
	}

	/** @return string[] */
	private function visibleNames(): array {
		return array_map(static fn ($f): string => $f->getName(), $this->service->listAll());
	}

	public function testRetiringRemovesARecordFromEveryDefaultRead(): void {
		$id = $this->place('Se retira');
		self::assertContains('Se retira', $this->visibleNames());

		$this->service->retire($id);

		self::assertNotContains('Se retira', $this->visibleNames());
		self::assertContains(
			'Se retira',
			array_map(static fn ($f): string => $f->getName(), $this->service->listRetired()),
		);
	}

	/**
	 * The one read that must NOT hide a retired record. A client already holding
	 * it has to be told, or it keeps drawing it on the map until someone reloads.
	 */
	public function testTheChangeFeedCarriesTheRetirementSoClientsCanStopDrawingIt(): void {
		$id = $this->place('Debe desaparecer del mapa');
		$cursor = $this->revisions->current();

		$this->service->retire($id);

		$changed = $this->service->changesSince($cursor)['features'];
		$retired = array_values(array_filter($changed, static fn (array $f): bool => $f['id'] === $id));

		self::assertCount(1, $retired, 'the retirement must reach clients through the cursor');
		self::assertTrue($retired[0]['retired']);
	}

	public function testARestoredRecordComesBackIntactWithItsHistory(): void {
		$id = $this->place('Vuelve entera', ['address' => 'Calle de Prueba 123']);
		$this->service->retire($id);

		$restored = $this->service->restore($id);

		self::assertFalse((bool)$restored->getRetired());
		self::assertSame('Vuelve entera', $restored->getName());
		self::assertSame('Calle de Prueba 123', $restored->getAddress());
		self::assertContains('Vuelve entera', $this->visibleNames());

		$actions = array_column($this->service->history($id), 'action');
		self::assertSame(
			[Action::Restored->value, Action::Retired->value, Action::Created->value],
			$actions,
			'history is append-only and keeps every step, newest first',
		);
	}

	public function testHistoryRecordsWhatChangedAndWhatItUsedToSay(): void {
		$id = $this->place('Nombre viejo', ['address' => 'Calle de Prueba 123']);

		$this->service->update($id, [
			'name' => 'Nombre nuevo',
			'subcategoryId' => (int)Server::get(SubcategoryMapper::class)->findAll()[0]->getId(),
			'address' => 'Calle de Prueba 123',
			'geometry' => ['type' => 'Point', 'coordinates' => [-70.58, -33.52]],
		]);

		$latest = $this->service->history($id)[0];

		self::assertSame(Action::Updated->value, $latest['action']);
		self::assertSame('Nombre viejo', $latest['changes']['name']['from']);
		self::assertSame('Nombre nuevo', $latest['changes']['name']['to']);
		// Untouched fields must not appear, or the real edit is buried.
		self::assertArrayNotHasKey('address', $latest['changes']);
	}

	public function testAnEditThatChangesNothingStillRecordsWhoTouchedIt(): void {
		$id = $this->place('Sin cambios', ['address' => 'Calle de Prueba 123']);
		$before = count($this->service->history($id));

		$this->service->update($id, [
			'name' => 'Sin cambios',
			'subcategoryId' => (int)Server::get(SubcategoryMapper::class)->findAll()[0]->getId(),
			'address' => 'Calle de Prueba 123',
			'geometry' => ['type' => 'Point', 'coordinates' => [-70.58, -33.52]],
		]);

		self::assertCount($before + 1, $this->service->history($id));
		self::assertNull($this->service->history($id)[0]['changes'], 'no fields changed, so no diff');
	}

	public function testNoCodePathCanHardDeleteAFeature(): void {
		$id = $this->place('Indestructible');

		$this->expectException(BadFunctionCallException::class);
		$this->features->delete($this->features->find($id));
	}

	public function testRetirementIsRecordedAgainstThePersonWhoDidIt(): void {
		$id = $this->place('Con autor');
		$before = new \DateTimeImmutable('@' . time());
		$this->service->retire($id);
		$after = new \DateTimeImmutable('@' . time());

		$entry = $this->service->history($id)[0];

		self::assertSame(Action::Retired->value, $entry['action']);
		// No session in the test runner, so nobody is the honest answer — null
		// means "no person behind it", which is also what an occ import records.
		self::assertNull($entry['actor']);
		// An instant with its offset spelt out, and the real one: a column read in
		// the wrong zone lands hours outside the bracket (#211).
		self::assertMatchesRegularExpression('/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$/', $entry['changedAt']);
		$changedAt = new \DateTimeImmutable($entry['changedAt']);
		self::assertTrue($before <= $changedAt && $changedAt <= $after);
	}

	/**
	 * History is append-only and never tidied, so a second "Retirado" entry
	 * describing nothing would sit there permanently.
	 */
	public function testRetiringSomethingAlreadyRetiredIsRefused(): void {
		$id = $this->place('Ya retirada');
		$this->service->retire($id);

		$this->expectException(InvalidFeatureException::class);
		$this->service->retire($id);
	}

	public function testRestoringSomethingThatIsNotRetiredIsRefused(): void {
		$id = $this->place('Nunca retirada');

		$this->expectException(InvalidFeatureException::class);
		$this->service->restore($id);
	}

	/**
	 * Someone holding a record their colleague has just retired must not be able
	 * to save into it: the edit would land in a record no map shows.
	 */
	public function testEditingARetiredRecordIsRefused(): void {
		$id = $this->place('Retirada y editada');
		$this->service->retire($id);

		$this->expectException(InvalidFeatureException::class);
		$this->service->update($id, [
			'name' => 'Otro nombre',
			'subcategoryId' => $this->anySubcategoryId(),
			'geometry' => null,
		]);
	}

	/**
	 * The diff must describe only what this save writes. A field the request did
	 * not mention is not written at all, so naming it as a change would credit
	 * this save with a colleague's edit.
	 */
	public function testTheDiffCoversOnlyFieldsTheRequestActuallySent(): void {
		$id = $this->place('Parcial', ['address' => 'Dirección original', 'phone' => '900000000']);

		$this->service->update($id, [
			'name' => 'Parcial',
			'subcategoryId' => $this->anySubcategoryId(),
			'phone' => '955555555',
			'geometry' => ['type' => 'Point', 'coordinates' => [-70.58, -33.52]],
		]);

		$changes = $this->service->history($id)[0]['changes'];

		self::assertSame('900000000', $changes['phone']['from']);
		self::assertArrayNotHasKey('address', $changes, 'address was never sent, so it did not change');
		self::assertSame('Dirección original', $this->features->find($id)->getAddress());
	}

	/** #304: the step drops `territorio_duplicate`, `merged_into` and `duplicates`; a record merged before stays Retired, with its history. */
	public function testARecordMergedBeforeTheStepStaysRetiredWithItsHistory(): void {
		$survivor = $this->place('Conservado');
		$merged = $this->place('Fusionado');
		$this->service->retire($merged);
		// The schema before the step, which this code cannot read: step 001300 adds `territorio_duplicate` and `merged_into` back.
		$this->migrate('001300Date20260808140000');
		$db = Server::get(IDBConnection::class);
		foreach (['territorio_feature' => ['merged_into', $survivor, $merged], 'territorio_revision' => ['action', 'merged', $this->revisions->current()]] as $table => [$column, $value, $id]) {
			$qb = $db->getQueryBuilder();
			$qb->update($table)->set($column, $qb->createNamedParameter($value))->where($qb->expr()->eq('id', $qb->createNamedParameter($id)))->executeStatement();
		}

		$this->migrate('001900Date20261215000000');
		// Again: on a schema the step already left, every guard finds nothing to drop.
		$this->migrate('001900Date20261215000000');

		$schema = new SchemaWrapper(Server::get(Connection::class));
		self::assertFalse($schema->hasTable('territorio_duplicate'));
		self::assertFalse($schema->getTable('territorio_feature')->hasColumn('merged_into'));
		self::assertFalse($schema->getTable('territorio_import')->hasColumn('duplicates'));
		self::assertTrue($this->features->find($merged)->getRetired());
		self::assertSame(['merged', 'created'], array_column($this->service->history($merged), 'action'));
	}

	/** #307: an upgrade from 0.82.0, the last release, runs EnsureSeedData alone and drops the Dataset's `origin`. */
	public function testAnUpgradeFromTheLastReleaseRunsOnlyTheSeedStepAndDropsTheOriginColumn(): void {
		$db = Server::get(IDBConnection::class);
		// 0.82.0's schema: the Dataset has `origin`, and step 001900 has not run.
		$db->executeStatement('ALTER TABLE *PREFIX*territorio_dataset ADD COLUMN IF NOT EXISTS origin VARCHAR(16)');
		$db->executeStatement("DELETE FROM *PREFIX*migrations WHERE app = 'territorio' AND version = '001900Date20261215000000'");
		$steps = [];
		$listener = function (RepairStepEvent $event) use (&$steps): void {
			$steps[] = $event->getStepName();
		};
		$dispatcher = Server::get(IEventDispatcher::class);
		$dispatcher->addListener(RepairStepEvent::class, $listener);
		Server::get(IAppManager::class)->upgradeApp('territorio');
		$dispatcher->removeListener(RepairStepEvent::class, $listener);

		self::assertSame(['Territorio: ensure the taxonomy and the revision cursor exist'], $steps);
		self::assertFalse((new SchemaWrapper(Server::get(Connection::class)))->getTable('territorio_dataset')->hasColumn('origin'));
	}
}
