<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Tests\Integration;

use PHPUnit\Framework\Attributes\DataProvider;

/**
 * A removed route answers Nextcloud's own 404 to a signed-in person, not one of the app's (#304, #305, #476).
 * Each request has a live Place to read, so a route that still exists has a record to answer with.
 */
final class RemovedRoutesTest extends IntegrationTestCase {
	/** @return array<string, array{string, string}> */
	public static function removed(): array {
		return [
			'duplicate queue' => ['GET', '/index.php/apps/territorio/duplicates'],
			'merge' => ['POST', '/index.php/apps/territorio/duplicates/1/merge'],
			'dismiss' => ['POST', '/index.php/apps/territorio/duplicates/1/dismiss'],
			'street names' => ['GET', '/index.php/apps/territorio/boundaries/names'],
			'OCS counts' => ['GET', '/ocs/v2.php/apps/territorio/api/v1/counts'],
			'OCS record' => ['GET', '/ocs/v2.php/apps/territorio/api/v1/features/%d'],
			'OCS Subcategory' => ['GET', '/ocs/v2.php/apps/territorio/api/v1/subcategories/division_territorial/sector/features'],
		];
	}

	#[DataProvider('removed')]
	public function testItAnswers404(string $method, string $path): void {
		$response = $this->request($method, sprintf($path, $this->place('Lugar leído')), ['http_errors' => false]);

		self::assertSame(404, $response->getStatusCode());
		self::assertStringNotContainsString('application/json', $response->getHeader('Content-Type'));
	}
}
