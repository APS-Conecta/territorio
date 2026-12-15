<?php

declare(strict_types=1);

namespace OCA\Territorio\Tests\Integration;

use OCA\Territorio\Db\FeatureMapper;
use OCA\Territorio\Exception\InvalidFeatureException;
use OCA\Territorio\Service\ExportService;
use OCA\Territorio\Service\FeatureService;
use OCP\Server;

/** A Sector's Limit: the short text the team types (#306). The geometry is where the line runs. */
final class LimitTest extends IntegrationTestCase {
	private const TEXT = 'Av. Santa Amalia, Perú, José Miguel Carrera';

	/** Somewhere other than the boundary every Sector fixture starts on. */
	private const MOVED = [[[-70.59, -33.53], [-70.55, -33.53], [-70.55, -33.49], [-70.59, -33.49], [-70.59, -33.53]]];

	/** A Limit stored as parts: a typed stretch, then picked Boundary features, one name twice. */
	private const PARTS = [
		['name' => 'por detrás del colegio'],
		['featureId' => 7, 'name' => 'Avenida Vicuña Mackenna'],
		['featureId' => 8, 'name' => 'Canal San Carlos'],
		['featureId' => 9, 'name' => 'Avenida Vicuña Mackenna'],
	];

	/** PARTS as text: the picked names once each, then the typed stretches. */
	private const PARTS_TEXT = 'Avenida Vicuña Mackenna, Canal San Carlos, por detrás del colegio';

	private FeatureService $features;

	protected function setUp(): void {
		$this->features = Server::get(FeatureService::class);
	}

	private function stored(int $id): array {
		return Server::get(FeatureMapper::class)->find($id)->toClient();
	}

	/** @param array<string, mixed> $changes */
	private function update(int $id, array $changes): void {
		$this->features->update($id, ['name' => 'Sector ' . $id, 'subcategoryId' => $this->subcategoryIdBySlug('sector')] + $changes);
	}

	public function testTheLimitRoundTripsThroughRest(): void {
		$id = $this->sector('Sector por REST');

		$response = $this->request('PUT', '/index.php/apps/territorio/features/' . $id, [
			'json' => ['name' => 'Sector por REST', 'subcategoryId' => $this->subcategoryIdBySlug('sector'), 'limit' => self::TEXT],
		]);

		self::assertSame(self::TEXT, json_decode((string)$response->getBody(), true)['limit']);
		self::assertSame(self::TEXT, $this->stored($id)['limit']);
	}

	/** Adjusting by hand sends the geometry and says nothing about the Limit, so the Limit stays. */
	public function testTheLimitSurvivesHandAdjustmentOfTheGeometry(): void {
		$id = $this->sector('Sector que se ajusta', ['limit' => self::TEXT]);

		$this->update($id, ['geometry' => ['type' => 'Polygon', 'coordinates' => self::MOVED]]);

		$after = $this->stored($id);
		self::assertSame(self::TEXT, $after['limit']);
		self::assertSame(self::MOVED, $after['geometry']['coordinates']);
	}

	/** Sending a Limit is how it is changed, including to nothing; history says who changed it. */
	public function testTheLimitCanBeChangedAndClearedAndIsInHistory(): void {
		$id = $this->sector('Sector que cambia', ['limit' => self::TEXT]);

		$this->update($id, ['limit' => '  solo el canal  ']);
		self::assertSame('solo el canal', $this->stored($id)['limit']);
		self::assertSame(['from' => self::TEXT, 'to' => 'solo el canal'], $this->features->history($id)[0]['changes']['limit']);

		$this->update($id, ['limit' => '']);
		self::assertNull($this->stored($id)['limit']);
	}

	/** A Limit recorded as parts reads in history as the step's text, and the answer carries none of its parts. */
	public function testALimitRecordedAsPartsReadsAsTextInHistory(): void {
		$id = $this->sector('Sector con historia', ['limit' => self::TEXT]);
		$this->update($id, ['limit' => json_encode(self::PARTS, JSON_UNESCAPED_UNICODE)]);

		$body = (string)$this->request('GET', '/index.php/apps/territorio/features/' . $id . '/history')->getBody();

		self::assertSame(['from' => self::TEXT, 'to' => self::PARTS_TEXT], json_decode($body, true)[0]['changes']['limit']);
		self::assertStringNotContainsString('featureId', $body);
	}

	/** A Limit sent as a list of parts is not text: it is refused and the stored text stays. */
	public function testAStructuredLimitIsRefused(): void {
		$id = $this->sector('Sector con partes', ['limit' => self::TEXT]);

		try {
			$this->update($id, ['limit' => [['name' => 'Canal San Carlos']]]);
			self::fail('a list of parts was stored as a Limit');
		} catch (InvalidFeatureException) {
			self::assertSame(self::TEXT, $this->stored($id)['limit']);
		}
	}

	public function testTheLimitAppearsInExports(): void {
		$id = $this->sector('Sector que se exporta', ['limit' => self::TEXT]);

		$export = Server::get(ExportService::class);
		$geojson = json_decode($export->export([$id], 'geojson', false)['body'], true);
		self::assertSame(self::TEXT, $geojson['features'][0]['properties']['limite']);
		self::assertStringContainsString('"' . self::TEXT . '"', $export->export([$id], 'csv', false)['body']);
	}

	/** #306: the picked names once each, then the typed stretches; no parts is no Limit; any other Limit stays as it is. */
	public function testTheStepTurnsAStructuredLimitIntoText(): void {
		$structured = $this->sector('Sector de antes', ['limit' => json_encode(self::PARTS, JSON_UNESCAPED_UNICODE)]);
		$typed = $this->sector('Sector de ahora', ['limit' => self::TEXT]);
		$unnamed = $this->sector('Sector sin nombres', ['limit' => '["Perú"]']);
		$empty = $this->sector('Sector sin partes', ['limit' => '[]']);

		$this->migrate('002000Date20261215030600');
		// Again: the text the first run wrote is not parts, so nothing changes.
		$this->migrate('002000Date20261215030600');

		self::assertSame(self::PARTS_TEXT, $this->stored($structured)['limit']);
		self::assertSame(self::TEXT, $this->stored($typed)['limit']);
		self::assertSame('["Perú"]', $this->stored($unnamed)['limit']);
		self::assertNull($this->stored($empty)['limit']);
	}
}
