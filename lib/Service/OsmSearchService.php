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
use OCA\Territorio\Domain\RegionExtent;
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
 * Finds the streets and places of OpenStreetMap (ADR-0004): in Nominatim, its public search service, when a
 * person asks, and in the centre's own Place search, Photon, while a person types.
 *
 * The public service's policy binds whoever ships the app: https://operations.osmfoundation.org/policies/nominatim/
 */
class OsmSearchService {
	/** The app setting that holds the service's address, `/search` left out. */
	public const KEY_URL = 'osm_search_url';
	/** The one that holds the Place search's, `/api` left out. The suite writes it: its name is a contract with APS-Conecta/gestion-aio. */
	public const KEY_PLACES_URL = 'place_search_url';
	public const PUBLIC_SERVICE = 'https://nominatim.openstreetmap.org';
	public const MAX_TEXT = 200;
	/** The most results the service gives to one request, and so the most ids it is told to leave out. */
	public const MAX_RESULTS = 40;
	private const MAX_ROWS = 10;
	private const MAX_SECONDS = 10;
	/** For each of the two requests of a text, which the next one typed makes useless. */
	private const MAX_SECONDS_TYPING = 3;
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
	 * `ids` is all the service returned, for {@see searchRegion()} to leave out; null when there is
	 * no region to ask next.
	 *
	 * @return array{rows: list<array<string, mixed>>, ids: ?list<string>} rows as {@see OsmResult::toClient()} builds them
	 * @throws ServerFaultException when the service gives no usable answer
	 */
	public function search(string $text, BoundingBox $onScreen): array {
		$results = array_filter(array_map(OsmResult::read(...), $this->ask($text, $this->nearest($onScreen))));

		return ['rows' => $this->rows(OsmResult::joinStreets($this->withoutRecorded($results))), 'ids' => RegionExtent::forCut($this->comuna->get()->cut) === null ? null : array_column($results, 'id')];
	}

	/**
	 * Those found in the Region extent, each with its city; none when there is no region.
	 *
	 * @param list<string> $without the OpenStreetMap ids to leave out
	 * @return array{rows: list<array<string, mixed>>, ids: null}
	 * @throws ServerFaultException when the service gives no usable answer
	 */
	public function searchRegion(string $text, array $without): array {
		$region = RegionExtent::forCut($this->comuna->get()->cut);
		if ($region === null) {
			return ['rows' => [], 'ids' => null];
		}
		$results = array_filter(array_map(OsmResult::read(...), $this->ask($text, $region->box(), $without)));
		$results = array_filter($results, static fn (OsmResult $result): bool => $region->holds($result->lon(), $result->lat()));

		return ['rows' => $this->rowsByCity($results), 'ids' => null];
	}

	/**
	 * Those the Place search finds for a text still being typed: the nearest first, then the country's, each with its city.
	 *
	 * @return list<array<string, mixed>>
	 * @throws ServerFaultException when it gives no usable answer, or there is none to ask
	 */
	public function searchPlaces(string $text, BoundingBox $onScreen): array {
		$found = [];
		foreach ([...$this->askPlaces($text, $this->nearest($onScreen)), ...$this->askPlaces($text, null)] as $feature) {
			$result = OsmResult::read($feature);
			if ($result !== null) {
				// The country's answer repeats some of the nearest.
				$found[$result->id] ??= $result;
			}
		}

		return $this->rowsByCity($found);
	}

	/** The box asked first: the Comuna extent, or the area on screen when there is none. */
	private function nearest(BoundingBox $onScreen): BoundingBox {
		return ComunaExtent::forCut($this->comuna->get()->cut)?->box() ?? $onScreen;
	}

	/**
	 * The rows of an area with several cities, where a name is another street in each: every row says its own.
	 *
	 * @param array<OsmResult> $results
	 * @return list<array<string, mixed>>
	 */
	private function rowsByCity(array $results): array {
		$results = OsmResult::joinStreets($this->withoutRecorded($results), byCity: true);
		$rows = $this->rows($results);
		foreach ($rows as $index => $row) {
			$rows[$index]['city'] = $results[$index]->city;
		}

		return $rows;
	}

	/**
	 * The first of the results, as the browser receives them.
	 *
	 * @param list<OsmResult> $results
	 * @return list<array<string, mixed>>
	 */
	private function rows(array $results): array {
		$ids = $this->taxonomy->subcategoryIds();
		$unclassified = $ids[implode('/', EnsureSeedData::FALLBACK)] ?? null;

		return array_map(
			static fn (OsmResult $result): array => $result->toClient($result->street ? null : $ids[$result->subcategory ?? ''] ?? $unclassified),
			array_slice($results, 0, self::MAX_ROWS),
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
	 * @param list<string> $without the OpenStreetMap ids to leave out
	 * @return array<mixed> the answer's features
	 * @throws ServerFaultException
	 */
	private function ask(string $text, BoundingBox $box, array $without = []): array {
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

			$features = $this->features($url . '/search', [
				'query' => [
					'q' => $text,
					'format' => 'geocodejson',
					'addressdetails' => 1,
					'polygon_geojson' => 1,
					'countrycodes' => 'cl',
					'accept-language' => 'es',
					'viewbox' => implode(',', [$box->minLon(), $box->minLat(), $box->maxLon(), $box->maxLat()]),
					'bounded' => 1,
					'limit' => self::MAX_RESULTS,
				] + ($without === [] ? [] : ['exclude_place_ids' => implode(',', $without)]),
				// The policy asks for the application's own name; the centre's never leaves.
				'headers' => ['User-Agent' => sprintf(
					'Territorio/%s (+https://github.com/APS-Conecta/territorio)',
					$this->apps->getAppVersion(Application::APP_ID),
				)],
				'timeout' => self::MAX_SECONDS,
			]);
			$cache->set($key, $features, self::KEEP_SECONDS);

			return $features;
		} catch (Throwable $e) {
			$this->logFailure('An OpenStreetMap search', $e);
			throw new ServerFaultException('OpenStreetMap no respondió.');
		}
	}

	/**
	 * One request to the Place search, for Chile alone.
	 *
	 * @param ?BoundingBox $box null for the whole country
	 * @return array<mixed> the answer's features
	 * @throws ServerFaultException
	 */
	private function askPlaces(string $text, ?BoundingBox $box): array {
		try {
			return $this->features(OsmSearchAddress::check($this->address->ofPlaces()) . '/api', [
				'query' => [
					'q' => $text,
					'countrycode' => 'CL',
					'lang' => 'es',
					// The whole line of a street.
					'geometry' => 'true',
				] + ($box === null ? ['limit' => self::MAX_ROWS] : [
					// Room for a street's pieces, and for the places the Registry holds.
					'limit' => 2 * self::MAX_ROWS,
					'bbox' => implode(',', [$box->minLon(), $box->minLat(), $box->maxLon(), $box->maxLat()]),
				]),
				'timeout' => self::MAX_SECONDS_TYPING,
				// It is on the suite's own network. Only this request may reach one.
				'nextcloud' => ['allow_local_address' => true],
			]);
		} catch (Throwable $e) {
			$this->logFailure('A Place search', $e);
			throw new ServerFaultException('unavailable');
		}
	}

	/**
	 * What a search service answers, within the limits any answer has.
	 *
	 * @param array<string, mixed> $options the HTTP client's, for this request
	 * @return array<mixed> the answer's features
	 * @throws Throwable when it is no answer
	 */
	private function features(string $url, array $options): array {
		$answer = $this->clients->newClient()->get($url, $options + [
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

		return $features;
	}

	/** Never the message, nor the exception: the HTTP client's repeats what was typed and what was answered. */
	private function logFailure(string $what, Throwable $e): void {
		$this->logger->warning(sprintf('%s failed: %s %d', $what, $e::class, $e->getCode()));
	}
}
