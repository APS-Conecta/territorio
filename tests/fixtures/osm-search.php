<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * One search in a process of its own, for OsmSearchTest. It says it is ready, searches when a line
 * arrives, and prints what happened. The app is built as the web server builds it; only the HTTP
 * client is wrapped, to write down when the request starts.
 */

use OCA\Territorio\Controller\OsmSearchController;
use OCP\Http\Client\IClient;
use OCP\Http\Client\IClientService;
use OCP\ICacheFactory;
use OCP\Server;

require __DIR__ . '/../integration/bootstrap.php';

$clients = new class(Server::get(IClientService::class)) implements IClientService {
	public ?int $started = null;

	public function __construct(
		private IClientService $clients,
	) {
	}

	public function newClient(): IClient {
		$this->started = hrtime(true);

		return $this->clients->newClient();
	}
};
\OC::$server->registerService(IClientService::class, static fn (): IClientService => $clients);
$controller = Server::get(OsmSearchController::class);

echo "ready\n";
fgets(STDIN);
$asked = hrtime(true);
$answer = $controller->search('farmacia', -33.55, -70.61, -33.5, -70.56);

echo json_encode([
	'memoryCache' => Server::get(ICacheFactory::class)->isAvailable(),
	'started' => $clients->started,
	'seconds' => (hrtime(true) - $asked) / 1e9,
	'status' => $answer->getStatus(),
	'message' => $answer->getData()['message'] ?? null,
]) . "\n";
