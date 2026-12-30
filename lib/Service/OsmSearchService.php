<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Service;

use GuzzleHttp\Psr7\DroppingStream;
use GuzzleHttp\Psr7\Utils;
use OCA\Territorio\AppInfo\Application;
use OCA\Territorio\Domain\BoundingBox;
use OCA\Territorio\Domain\ComunaExtent;
use OCA\Territorio\Domain\OsmResult;
use OCA\Territorio\Exception\ServerFaultException;
use OCA\Territorio\Migration\EnsureSeedData;
use OCP\App\IAppManager;
use OCP\AppFramework\Http;
use OCP\Http\Client\IClientService;
use OCP\IAppConfig;
use Psr\Log\LoggerInterface;
use Throwable;
use UnexpectedValueException;

/**
 * Asks OpenStreetMap's place search, Nominatim, for streets and places, when a person asks (ADR-0004).
 *
 * The service's policy binds whoever ships the app: https://operations.osmfoundation.org/policies/nominatim/
 */
class OsmSearchService {
	/** The app setting that holds the service's address, `/search` left out. */
	public const KEY_URL = 'osm_search_url';
	public const PUBLIC_SERVICE = 'https://nominatim.openstreetmap.org';
	public const MAX_TEXT = 200;
	private const MAX_ROWS = 10;
	private const MAX_SECONDS = 10;
	private const MAX_BYTES = 2 * 1024 * 1024;

	public function __construct(
		private IClientService $clients,
		private IAppConfig $appConfig,
		private ComunaConfig $comuna,
		private TaxonomyService $taxonomy,
		private IAppManager $apps,
		private LoggerInterface $logger,
	) {
	}

	/**
	 * The streets and places found in the Comuna extent, or in the area on screen when there is none.
	 *
	 * @return list<array<string, mixed>> as {@see OsmResult::toClient()} builds them
	 * @throws ServerFaultException when the service gives no usable answer
	 */
	public function search(string $text, BoundingBox $onScreen): array {
		$box = ComunaExtent::forCut($this->comuna->get()->cut)?->box() ?? $onScreen;
		$results = array_filter(array_map(OsmResult::read(...), $this->ask($text, $box)));
		$ids = $this->taxonomy->subcategoryIds();
		$unclassified = $ids[implode('/', EnsureSeedData::FALLBACK)] ?? null;

		return array_map(
			static fn (OsmResult $result): array => $result->toClient($result->street ? null : $ids[$result->subcategory ?? ''] ?? $unclassified),
			array_slice($results, 0, self::MAX_ROWS),
		);
	}

	/**
	 * One request, with the parameters of spec #467 and no others.
	 *
	 * @return array<mixed> the answer's features
	 * @throws ServerFaultException
	 */
	private function ask(string $text, BoundingBox $box): array {
		try {
			$url = $this->appConfig->getValueString(Application::APP_ID, self::KEY_URL, self::PUBLIC_SERVICE);
			if (!in_array(strtolower((string)parse_url($url, PHP_URL_SCHEME)), ['http', 'https'], true)) {
				throw new UnexpectedValueException();
			}

			$answer = $this->clients->newClient()->get(rtrim($url, '/') . '/search', [
				'query' => [
					'q' => $text,
					'format' => 'geocodejson',
					'addressdetails' => 1,
					'polygon_geojson' => 1,
					'countrycodes' => 'cl',
					'accept-language' => 'es',
					'viewbox' => implode(',', [$box->minLon(), $box->minLat(), $box->maxLon(), $box->maxLat()]),
					'bounded' => 1,
					'limit' => 40,
				],
				// The policy asks for the application's own name; the centre's never leaves.
				'headers' => ['User-Agent' => sprintf(
					'Territorio/%s (+https://github.com/APS-Conecta/territorio)',
					$this->apps->getAppVersion(Application::APP_ID),
				)],
				'timeout' => self::MAX_SECONDS,
				'allow_redirects' => false,
				// It takes no byte past the limit, and the HTTP client then ends the request as failed.
				'sink' => new DroppingStream(Utils::streamFor(), self::MAX_BYTES),
			]);
			if ($answer->getStatusCode() !== Http::STATUS_OK) {
				throw new UnexpectedValueException('', $answer->getStatusCode());
			}

			$features = json_decode($answer->getBody(), true, flags: JSON_THROW_ON_ERROR)['features'] ?? null;

			return is_array($features) ? $features : throw new UnexpectedValueException();
		} catch (Throwable $e) {
			// Never the message, nor the exception: the HTTP client's repeats what was typed and what was answered.
			$this->logger->warning(sprintf('An OpenStreetMap search failed: %s %d', $e::class, $e->getCode()));
			throw new ServerFaultException('OpenStreetMap no respondió.');
		}
	}
}
