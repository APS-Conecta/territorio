<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Tests\Integration;

use OCA\Territorio\Db\FeatureMapper;
use OCA\Territorio\Service\ExportService;
use OCA\Territorio\Service\FeatureService;
use OCP\IDBConnection;
use OCP\Server;

/** A Sector population: its registered people and the date of that count (#320). */
final class PopulationTest extends IntegrationTestCase {
	private const OFF_SECTOR = 'Quita la población inscrita y su fecha: solo un Sector las tiene.';
	private const BAD_NUMBER = 'Escribe la población inscrita como un número entero de 0 a 999999999.';
	private const BAD_DATE = 'Escribe la fecha de la población como AAAA-MM-DD.';

	private FeatureService $features;

	protected function setUp(): void {
		$this->features = Server::get(FeatureService::class);
	}

	private function stored(int $id): array {
		return Server::get(FeatureMapper::class)->find($id)->toClient();
	}

	/** @return array{0: int, 1: string} status and message */
	private function save(string $method, string $path, array $body): array {
		$response = $this->request($method, '/index.php/apps/territorio/features' . $path, ['json' => $body, 'http_errors' => false]);
		$answer = json_decode((string)$response->getBody(), true);
		if ($method === 'POST' && isset($answer['id'])) {
			$this->created[] = (int)$answer['id'];
		}

		return [$response->getStatusCode(), $answer['message'] ?? ''];
	}

	/** @return array<string, mixed> */
	private function body(string $slug, array $extra): array {
		return ['name' => 'Población ' . $slug, 'subcategoryId' => $this->subcategoryIdBySlug($slug), 'geometry' => self::BOUNDARY] + $extra;
	}

	public function testPopulationAndDateRoundTripThroughRest(): void {
		[$status] = $this->save('POST', '', $this->body('sector', ['population' => 12430, 'populationDate' => '2026-08-31']));
		self::assertSame(200, $status);
		$id = end($this->created);
		self::assertSame(12430, $this->stored($id)['population']);
		self::assertSame('2026-08-31', $this->stored($id)['populationDate']);

		// Zero is a count, and the wire's text is read as the number.
		$this->save('PUT', '/' . $id, $this->body('sector', ['population' => '0', 'populationDate' => '2026-09-01']));
		self::assertSame(0, $this->stored($id)['population']);
		self::assertSame(['from' => 12430, 'to' => 0], $this->features->history($id)[0]['changes']['population']);
		self::assertSame(['from' => '2026-08-31', 'to' => '2026-09-01'], $this->features->history($id)[0]['changes']['populationDate']);

		// A save that says nothing keeps them; sent empty, they are cleared.
		$this->save('PUT', '/' . $id, $this->body('sector', []));
		self::assertSame(0, $this->stored($id)['population']);
		$this->save('PUT', '/' . $id, $this->body('sector', ['population' => '', 'populationDate' => '']));
		self::assertNull($this->stored($id)['population']);
		self::assertNull($this->stored($id)['populationDate']);
	}

	public function testOnlyASectorTakesAPopulationOnCreateAndUpdate(): void {
		$id = $this->place('Población en un Lugar');
		foreach ([['population' => 5], ['populationDate' => '2026-08-31']] as $extra) {
			self::assertSame([422, self::OFF_SECTOR], $this->save('POST', '', $this->body('otro', $extra)));
			self::assertSame([422, self::OFF_SECTOR], $this->save('PUT', '/' . $id, $this->body('otro', $extra)));
		}
		self::assertNull($this->stored($id)['population']);
		// Empty values say nothing about a population, so they are no refusal.
		self::assertSame(200, $this->save('PUT', '/' . $id, $this->body('otro', ['population' => '', 'populationDate' => null]))[0]);
	}

	public function testABadPopulationOrDateIsRefused(): void {
		$id = $this->sector('Sector con cifras', ['population' => 999999999]);
		foreach ([-1, '-1', 12.5, 'mil', 1000000000] as $bad) {
			self::assertSame([422, self::BAD_NUMBER], $this->save('PUT', '/' . $id, $this->body('sector', ['population' => $bad])), var_export($bad, true));
			self::assertSame([422, self::BAD_NUMBER], $this->save('POST', '', $this->body('sector', ['population' => $bad])), var_export($bad, true));
		}
		foreach (['31-08-2026', '2026-02-30', '0000-01-01'] as $bad) {
			self::assertSame([422, self::BAD_DATE], $this->save('PUT', '/' . $id, $this->body('sector', ['populationDate' => $bad])), $bad);
		}
		self::assertSame(999999999, $this->stored($id)['population']);
		self::assertNull($this->stored($id)['populationDate']);
	}

	/** As a Sector's Limit: reclassified, the record keeps what it holds, and takes no new one. */
	public function testAReclassifiedSectorKeepsItsPopulation(): void {
		$id = $this->sector('Sector reclasificado', ['population' => 800]);

		self::assertSame([422, self::OFF_SECTOR], $this->save('PUT', '/' . $id, $this->body('colegio', ['population' => 800])));
		self::assertSame(200, $this->save('PUT', '/' . $id, $this->body('colegio', []))[0]);
		self::assertSame(800, $this->stored($id)['population']);
	}

	public function testPopulationAppearsInExports(): void {
		$id = $this->sector('Sector poblado que se exporta', ['population' => 12430, 'populationDate' => '2026-08-31']);
		$export = Server::get(ExportService::class);

		$properties = json_decode($export->export([$id], 'geojson', false)['body'], true)['features'][0]['properties'];
		self::assertSame(12430, $properties['population']);
		self::assertSame('2026-08-31', $properties['population_date']);
		$csv = $export->export([$id], 'csv', false)['body'];
		self::assertStringContainsString('"Población inscrita",Al', $csv);
		self::assertStringContainsString(',12430,2026-08-31,', $csv);
	}

	/** An install from before #320 gets the two columns from the step. */
	public function testTheStepAddsTheColumns(): void {
		$db = Server::get(IDBConnection::class);
		foreach (['population', 'population_date'] as $column) {
			$db->executeStatement('ALTER TABLE *PREFIX*territorio_feature DROP COLUMN ' . $column);
		}

		$this->migrate('002100Date20261222000000');

		$id = $this->sector('Sector tras el paso', ['population' => 3, 'populationDate' => '2026-01-01']);
		self::assertSame(3, $this->stored($id)['population']);
		self::assertSame('2026-01-01', $this->stored($id)['populationDate']);
	}
}
