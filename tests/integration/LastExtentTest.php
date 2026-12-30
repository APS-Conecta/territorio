<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Tests\Integration;

use OCA\Territorio\Controller\PageController;
use OCA\Territorio\Service\ComunaConfig;
use OCA\Territorio\Service\FeatureService;
use OCA\Territorio\Service\OsmSearchAddress;
use OCA\Territorio\Service\TaxonomyService;
use OCP\AppFramework\Http;
use OCP\AppFramework\Services\IInitialState;
use OCP\Config\IUserConfig;
use OCP\IRequest;
use OCP\Server;
use PHPUnit\Framework\TestCase;

/**
 * A person's last extent (CONTEXT.md «View»), written through the page's own route and
 * read back from the initial state the page serves them.
 */
final class LastExtentTest extends TestCase {
	private const ONE = 'last-extent-one';
	private const TWO = 'last-extent-two';

	protected function tearDown(): void {
		foreach ([self::ONE, self::TWO] as $person) {
			Server::get(IUserConfig::class)->deleteUserConfig($person, 'territorio', 'last_extent');
		}
	}

	public function testEachPersonIsServedTheirOwnLastExtentAndNobodyElses(): void {
		self::assertNull($this->served(self::ONE));

		$this->keep(self::ONE, -33.52, -70.59, 15, 1700000000000);
		self::assertNull($this->served(self::TWO));

		$this->keep(self::TWO, -36.6, -72.1, 12, 1700000000001);
		self::assertEquals(['lat' => -33.52, 'lng' => -70.59, 'zoom' => 15, 'at' => 1700000000000], $this->served(self::ONE));
		self::assertEquals(['lat' => -36.6, 'lng' => -72.1, 'zoom' => 12, 'at' => 1700000000001], $this->served(self::TWO));
	}

	/** @return array<string, array{mixed, mixed, mixed, int}> */
	public static function bodies(): array {
		return [
			'the south-west end' => [-90, -180, 0, Http::STATUS_OK],
			'the north-east end' => [90.0, 180.0, 18, Http::STATUS_OK],
			'past the south pole' => [-90.1, -70.6, 15, Http::STATUS_UNPROCESSABLE_ENTITY],
			'past the north pole' => [90.1, -70.6, 15, Http::STATUS_UNPROCESSABLE_ENTITY],
			'west of the world' => [-33.5, -180.1, 15, Http::STATUS_UNPROCESSABLE_ENTITY],
			'east of the world' => [-33.5, 180.1, 15, Http::STATUS_UNPROCESSABLE_ENTITY],
			'below the widest zoom' => [-33.5, -70.6, -1, Http::STATUS_UNPROCESSABLE_ENTITY],
			'past the closest zoom' => [-33.5, -70.6, 19, Http::STATUS_UNPROCESSABLE_ENTITY],
			'text' => ['-33.5', -70.6, 15, Http::STATUS_UNPROCESSABLE_ENTITY],
			'a list' => [-33.5, [-70.6], 15, Http::STATUS_UNPROCESSABLE_ENTITY],
			'nothing' => [null, null, null, Http::STATUS_UNPROCESSABLE_ENTITY],
			'left at the first instant' => [-33.5, -70.6, 15, Http::STATUS_OK, 0],
			'left before it' => [-33.5, -70.6, 15, Http::STATUS_UNPROCESSABLE_ENTITY, -1],
			'left at no instant' => [-33.5, -70.6, 15, Http::STATUS_UNPROCESSABLE_ENTITY, null],
			'left past every instant' => [-33.5, -70.6, 15, Http::STATUS_UNPROCESSABLE_ENTITY, INF],
		];
	}

	/** @dataProvider bodies */
	public function testOnlyNumbersInRangeAreKept(mixed $lat, mixed $lng, mixed $zoom, int $status, mixed $at = 1): void {
		self::assertSame($status, $this->keep(self::ONE, $lat, $lng, $zoom, $at));
		self::assertSame($status === Http::STATUS_OK, $this->served(self::ONE) !== null);
	}

	/**
	 * The closest zoom is written once in the map's tile layer and once in the controller.
	 * PHP and JS cannot share a constant, so this is what keeps the two from parting.
	 */
	public function testTheClosestZoomKeptIsTheMapsOwn(): void {
		$source = (string)file_get_contents(dirname(__DIR__, 2) . '/src/tiles.js');
		self::assertSame(1, preg_match_all('/maxZoom: (\d+)/', $source, $match), 'src/tiles.js must set one maxZoom');
		$closest = (int)$match[1][0];

		self::assertSame(Http::STATUS_OK, $this->keep(self::ONE, -33.5, -70.6, $closest));
		self::assertSame($closest, $this->served(self::ONE)['zoom']);
		self::assertSame(Http::STATUS_UNPROCESSABLE_ENTITY, $this->keep(self::ONE, -33.5, -70.6, $closest + 1));
	}

	private function keep(string $person, mixed $lat, mixed $lng, mixed $zoom, mixed $at = 1): int {
		return $this->page($person, $this->createStub(IInitialState::class))
			->keepLastExtent($lat, $lng, $zoom, $at)->getStatus();
	}

	/** The `lastExtent` initial state of the page as `$person` opens it. */
	private function served(string $person): ?array {
		$served = [];
		$state = $this->createStub(IInitialState::class);
		$state->method('provideInitialState')->willReturnCallback(
			static function (string $key, mixed $data) use (&$served): void {
				$served[$key] = $data;
			},
		);
		$this->page($person, $state)->index();

		self::assertArrayHasKey('lastExtent', $served);
		return $served['lastExtent'];
	}

	/** The page's controller as the app wires it, for `$person`. */
	private function page(string $person, IInitialState $state): PageController {
		return new PageController(
			Server::get(IRequest::class),
			$state,
			Server::get(ComunaConfig::class),
			Server::get(TaxonomyService::class),
			Server::get(FeatureService::class),
			Server::get(IUserConfig::class),
			Server::get(OsmSearchAddress::class),
			$person,
		);
	}
}
