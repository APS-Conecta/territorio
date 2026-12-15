<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Tests\Integration;

use OCP\Http\Client\IClientService;
use OCP\Server;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

/** A removed route answers Nextcloud's own 404 to a signed-in person, not one of the app's (#304). */
final class RemovedRoutesTest extends TestCase {
	/** @return array<string, array{string, string}> */
	public static function removed(): array {
		return [
			'duplicate queue' => ['GET', '/duplicates'],
			'merge' => ['POST', '/duplicates/1/merge'],
			'dismiss' => ['POST', '/duplicates/1/dismiss'],
		];
	}

	#[DataProvider('removed')]
	public function testItAnswers404(string $method, string $path): void {
		$response = Server::get(IClientService::class)->newClient()->request($method, 'http://localhost/index.php/apps/territorio' . $path, [
			'auth' => ['admin', 'dev'],
			'headers' => ['OCS-APIRequest' => 'true'],
			'http_errors' => false,
			'nextcloud' => ['allow_local_address' => true],
		]);

		self::assertSame(404, $response->getStatusCode());
		self::assertStringNotContainsString('application/json', $response->getHeader('Content-Type'));
	}
}
