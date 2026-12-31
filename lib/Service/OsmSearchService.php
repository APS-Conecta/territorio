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
	/** For all the requests of a text being typed, which the next one makes useless, and for each of them. */
	private const MAX_SECONDS_TYPING = 6;
	private const MAX_SECONDS_PLACES = 3;
	/** The rows kept for the country's best, so that distance never hides a place typed by its name. */
	private const MAX_FAR = 3;
	/** What is listed after every other place: stops, car parks, access roads and paths carry the name of what they lead to. */
	private const LISTED_LAST = [
		'osm.highway.bus_stop',
		'osm.public_transport.platform',
		'osm.public_transport.stop_position',
		'osm.amenity.parking',
		'osm.amenity.parking_entrance',
		'osm.highway.service',
		'osm.highway.footway',
		'osm.highway.path',
		'osm.highway.steps',
	];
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

		return ['rows' => $this->rowsByCity(OsmResult::joinStreets($this->withoutRecorded($results), byCity: true)), 'ids' => null];
	}

	/**
	 * Those the Place search finds for a text still being typed, each with its city: the Comuna extent's first, then
	 * those of a box a degree wider on each side, then the country's best, and last the Comuna's stops, car parks and paths.
	 *
	 * Only those every typed word fits ({@see OsmResult::fits()}), unless none does. A request that fails loses its own part alone.
	 *
	 * @return list<array<string, mixed>>
	 * @throws ServerFaultException when it gives no usable answer, or there is none to ask
	 */
	public function searchPlaces(string $text, BoundingBox $onScreen): array {
		$until = hrtime(true) / 1e9 + self::MAX_SECONDS_TYPING;
		$box = $this->nearest($onScreen);
		$wider = BoundingBox::fromBounds(
			max(-90, $box->minLat() - 1),
			max(-180, $box->minLon() - 1),
			min(90, $box->maxLat() + 1),
			min(180, $box->maxLon() + 1),
		);
		$ofComuna = $this->askPlaces($text, $box, $until);
		$around = $this->askPlaces($text, $wider, $until);
		$ofChile = $this->askPlaces($text, null, $until);
		if ($ofComuna === null && $around === null && $ofChile === null) {
			throw new ServerFaultException('unavailable');
		}
		// An answer repeats some of the one before: each is kept where it came first.
		$near = ($ofComuna ?? []) + ($around ?? []);
		$found = $near + ($ofChile ?? []);

		$fits = static fn (OsmResult $result): bool => $result->fits($text);
		$fitting = array_filter($found, $fits);
		$results = $this->nearestFirst($fitting, $near);
		if (count($results) < self::MAX_ROWS) {
			$last = array_filter($this->askPlaces($text, $box, $until, last: true) ?? [], $fits);
			$fitting += $last;
			$results = OsmResult::joinStreets([...$results, ...$this->withoutRecorded($last)], byCity: true);
		}

		return $this->rowsByCity($fitting === [] ? $this->nearestFirst($found, $near) : $results);
	}

	/**
	 * The results to list: those of $near, and up to MAX_FAR of the rest, for which room is kept.
	 *
	 * @param array<string, OsmResult> $results
	 * @param array<string, OsmResult> $near by their ids
	 * @return list<OsmResult>
	 */
	private function nearestFirst(array $results, array $near): array {
		$results = OsmResult::joinStreets($this->withoutRecorded($results), byCity: true);
		$isNear = static fn (OsmResult $result): bool => isset($near[$result->id]);
		$far = array_slice(array_filter($results, static fn (OsmResult $result): bool => !$isNear($result)), 0, self::MAX_FAR);

		return [...array_slice(array_filter($results, $isNear), 0, self::MAX_ROWS - count($far)), ...$far];
	}

	/** The box asked first: the Comuna extent, or the area on screen when there is none. */
	private function nearest(BoundingBox $onScreen): BoundingBox {
		return ComunaExtent::forCut($this->comuna->get()->cut)?->box() ?? $onScreen;
	}

	/**
	 * The rows of an area with several cities, where a name is another street in each: every row says its own.
	 *
	 * @param list<OsmResult> $results
	 * @return list<array<string, mixed>>
	 */
	private function rowsByCity(array $results): array {
		$rows = $this->rows($results);
		foreach ($rows as $index => $row) {
			$rows[$index]['city'] = $results[$index]->shownCity();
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
		if ($results === []) {
			return [];
		}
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
	 * @param float $until when the text's time ends
	 * @param bool $last asks for what LISTED_LAST names and nothing else, which is left out otherwise
	 * @return ?array<string, OsmResult> by their ids; null when it gives no usable answer
	 */
	private function askPlaces(string $text, ?BoundingBox $box, float $until, bool $last = false): ?array {
		try {
			$seconds = min(self::MAX_SECONDS_PLACES, $until - hrtime(true) / 1e9);
			if ($seconds < 0.001) {
				// The HTTP client counts whole milliseconds and takes 0 for no limit.
				throw new UnexpectedValueException();
			}
			$features = $this->features(OsmSearchAddress::check($this->address->ofPlaces()) . '/api', [
				// Written out, because Photon takes `exclude` repeated and the values of `include` in one.
				'query' => http_build_query([
					'q' => $text,
					'countrycode' => 'CL',
					'lang' => 'es',
					// The whole line of a street.
					'geometry' => 'true',
					// In a box, room for a street's pieces, and for the places the Registry holds.
					'limit' => $box === null || $last ? self::MAX_ROWS : 2 * self::MAX_ROWS,
				] + ($box === null ? [] : [
					'bbox' => implode(',', [$box->minLon(), $box->minLat(), $box->maxLon(), $box->maxLat()]),
				])) . ($last ? '&include=' . implode(',', self::LISTED_LAST) : '&exclude=' . implode('&exclude=', self::LISTED_LAST)),
				'timeout' => $seconds,
				// It is on the suite's own network. Only this request may reach one.
				'nextcloud' => ['allow_local_address' => true],
			]);
			$results = array_filter(array_map(OsmResult::read(...), $features));

			return array_column($results, null, 'id');
		} catch (Throwable $e) {
			$this->logFailure('A Place search', $e);

			return null;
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
