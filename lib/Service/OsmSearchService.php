<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Service;

use APS\Common\Text;
use GuzzleHttp\Psr7\DroppingStream;
use GuzzleHttp\Psr7\Utils;
use OCA\Territorio\AppInfo\Application;
use OCA\Territorio\Db\FeatureMapper;
use OCA\Territorio\Domain\BoundingBox;
use OCA\Territorio\Domain\ComunaExtent;
use OCA\Territorio\Domain\OsmResult;
use OCA\Territorio\Exception\ServerFaultException;
use OCA\Territorio\Migration\EnsureSeedData;
use OCP\App\IAppManager;
use OCP\AppFramework\Http;
use OCP\Http\Client\IClientService;
use OCP\ICacheFactory;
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
	private const SAME_PLACE_METRES = 200;
	private const KEEP_SECONDS = 24 * 60 * 60;

	public function __construct(
		private IClientService $clients,
		private OsmSearchAddress $address,
		private ComunaConfig $comuna,
		private TaxonomyService $taxonomy,
		private IAppManager $apps,
		private LoggerInterface $logger,
		private FeatureMapper $features,
		private ICacheFactory $caches,
		private OsmSearchPace $pace,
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
		$results = $this->withoutRecorded($results);
		$ids = $this->taxonomy->subcategoryIds();
		$unclassified = $ids[implode('/', EnsureSeedData::FALLBACK)] ?? null;

		return array_map(
			static fn (OsmResult $result): array => $result->toClient($result->street ? null : $ids[$result->subcategory ?? ''] ?? $unclassified),
			array_slice(OsmResult::joinStreets($results), 0, self::MAX_ROWS),
		);
	}

	/**
	 * Leaves out the places the Registry already holds: a live record of the same name, within
	 * SAME_PLACE_METRES. It only hides them here; an import matches on the external id and nothing else (ADR-0003).
	 *
	 * @param array<OsmResult> $results
	 * @return array<OsmResult>
	 */
	private function withoutRecorded(array $results): array {
		$recorded = [];
		foreach ($this->features->namesAndBoxes() as ['name' => $name, 'box' => $box]) {
			$recorded[Text::fold($name)][] = $box;
		}

		return array_filter($results, static function (OsmResult $result) use ($recorded): bool {
			$metres = array_map($result->box->metresTo(...), $recorded[Text::fold($result->name)] ?? []);

			return $result->street || $metres === [] || min($metres) > self::SAME_PLACE_METRES;
		});
	}

	/**
	 * One request, with the parameters of spec #467 and no others, unless a good answer was kept.
	 *
	 * @return array<mixed> the answer's features
	 * @throws ServerFaultException
	 */
	private function ask(string $text, BoundingBox $box): array {
		try {
			$url = OsmSearchAddress::check($this->address->get());

			$cache = $this->caches->createDistributed('territorio-osm-search/');
			// Hashed, so that no key shows what was typed. Every argument that changes the request is in it.
			$key = hash('sha256', serialize([$url, func_get_args()]));
			$kept = $cache->get($key);
			if (is_array($kept)) {
				return $kept;
			}
			$this->pace->wait();

			$answer = $this->clients->newClient()->get($url . '/search', [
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

			if (!is_array($features)) {
				throw new UnexpectedValueException();
			}
			$cache->set($key, $features, self::KEEP_SECONDS);

			return $features;
		} catch (Throwable $e) {
			// Never the message, nor the exception: the HTTP client's repeats what was typed and what was answered.
			$this->logger->warning(sprintf('An OpenStreetMap search failed: %s %d', $e::class, $e->getCode()));
			throw new ServerFaultException('OpenStreetMap no respondió.');
		}
	}
}
