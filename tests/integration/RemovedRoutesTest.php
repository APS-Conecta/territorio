<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Tests\Integration;

use OCP\Http\Client\IClientService;
use OCP\Server;
use PHPUnit\Framework\Attributes\DataProvider;

/**
 * A removed route answers Nextcloud's own 404 to a signed-in person, not one of the app's (#304, #305).
 * Each request has a live Place to read, so a route that still exists has a record to answer with.
 */
final class RemovedRoutesTest extends IntegrationTestCase {
	/** @return array<string, array{string, string}> */
	public static function removed(): array {
		return [
			'duplicate queue' => ['GET', '/index.php/apps/territorio/duplicates'],
			'merge' => ['POST', '/index.php/apps/territorio/duplicates/1/merge'],
			'dismiss' => ['POST', '/index.php/apps/territorio/duplicates/1/dismiss'],
			'OCS counts' => ['GET', '/ocs/v2.php/apps/territorio/api/v1/counts'],
			'OCS record' => ['GET', '/ocs/v2.php/apps/territorio/api/v1/features/%d'],
			'OCS Subcategory' => ['GET', '/ocs/v2.php/apps/territorio/api/v1/subcategories/division_territorial/sector/features'],
		];
	}

	#[DataProvider('removed')]
	public function testItAnswers404(string $method, string $path): void {
		$response = Server::get(IClientService::class)->newClient()->request($method, 'http://localhost' . sprintf($path, $this->place('Lugar leído')), [
			'auth' => ['admin', 'dev'],
			'headers' => ['OCS-APIRequest' => 'true'],
			'http_errors' => false,
			'nextcloud' => ['allow_local_address' => true],
		]);

		self::assertSame(404, $response->getStatusCode());
		self::assertStringNotContainsString('application/json', $response->getHeader('Content-Type'));
	}
}
