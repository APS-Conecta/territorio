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
 * Finds the streets and places of OpenStreetMap (ADR-0004): in Nominatim, its public search service, when a
 * person asks, and in the centre's own Place search, Photon, while a person types and when they choose a street.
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
	private const MAX_RESULTS = 40;
	private const MAX_ROWS = 10;
	private const MAX_SECONDS = 10;
	/** For all the requests of a text being typed, which the next one makes useless, or of a street chosen, and for each of them. */
	private const MAX_SECONDS_TYPING = 6;
	private const MAX_SECONDS_PLACES = 3;
	/** The most Photon gives to one request. */
	private const MAX_PIECES = 50;
	/** How far around its own line a street that leaves the area of the list is looked for. */
	private const AROUND_DEGREES = 0.1;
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
	 * The streets and places found in the Comuna extent, or in the area on screen when there is none, and then
	 * those of all of Chile when they make fewer than MAX_ROWS rows. `failed` when only that second request did:
	 * the rows found are kept.
	 *
	 * @return array{rows: list<array<string, mixed>>, failed: bool} rows as {@see OsmResult::toClient()} builds them
	 * @throws ServerFaultException when the first request gives none
	 */
	public function search(string $text, BoundingBox $onScreen): array {
		$found = $this->ask($text, $this->nearest($onScreen));
		$results = OsmResult::joinStreets($this->withoutRecorded($found));
		$failed = false;
		if (count($results) < self::MAX_ROWS) {
			try {
				$found += $this->ask($text, null, array_keys($found));
				$results = OsmResult::joinStreets($this->withoutRecorded($found));
			} catch (ServerFaultException) {
				$failed = true;
			}
		}

		return ['rows' => $this->rows($results), 'failed' => $failed];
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
		$logged = false;
		$ofComuna = $this->askPlaces($text, $box, $until, $logged);
		$around = $this->askPlaces($text, $box->widenedBy(1), $until, $logged);
		$ofChile = $this->askPlaces($text, null, $until, $logged);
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
			$last = array_filter($this->askPlaces($text, $box, $until, $logged, last: true) ?? [], $fits);
			$fitting += $last;
			$results = OsmResult::joinStreets([...$results, ...$this->withoutRecorded($last)]);
		}

		return $this->rows($fitting === [] ? $this->nearestFirst($found, $near) : $results);
	}

	/**
	 * A street found while typing, whole: Photon leaves pieces of one name out of the list's answers, and none out of these.
	 *
	 * The box asked is the list's, or one around the street's own line when that leaves it. Each full answer has
	 * its box asked again in quarters. The first request that fails, or the end of their time, ends them: the
	 * pieces found are kept.
	 *
	 * @param string $name its row's, as $city and $line, the box of the line its row has
	 * @return ?array<string, mixed> its row with every piece found in its line, or null when none was
	 * @throws ServerFaultException when the first request gives no usable answer, or there is none to ask
	 */
	public function wholeStreet(string $name, string $city, BoundingBox $line, BoundingBox $onScreen): ?array {
		$until = hrtime(true) / 1e9 + self::MAX_SECONDS_TYPING;
		$box = $this->nearest($onScreen);
		$inside = $box->holds($line->minLon(), $line->minLat()) && $box->holds($line->maxLon(), $line->maxLat());
		$boxes = [$inside ? $box : $line->widenedBy(self::AROUND_DEGREES)];
		$logged = false;
		$pieces = null;
		while ($boxes !== []) {
			$box = array_shift($boxes);
			$features = $this->placeFeatures($name, $box, $until, $logged, self::MAX_PIECES, '&dedupe=0&osm_tag=highway');
			if ($features === null) {
				break;
			}
			$pieces = ($pieces ?? []) + self::read($features);
			if (count($features) >= self::MAX_PIECES) {
				array_push($boxes, ...$box->quarters());
			}
		}
		if ($pieces === null) {
			throw new ServerFaultException('unavailable');
		}
		$street = OsmResult::joinStreets(array_filter($pieces, static fn (OsmResult $piece): bool => $piece->isPieceOf($name, $city)));

		return ($street[0] ?? null)?->toClient(null);
	}

	/**
	 * The results to list: those of $near, and up to MAX_FAR of the rest, for which room is kept.
	 *
	 * @param array<string, OsmResult> $results
	 * @param array<string, OsmResult> $near by their ids
	 * @return list<OsmResult>
	 */
	private function nearestFirst(array $results, array $near): array {
		$results = OsmResult::joinStreets($this->withoutRecorded($results));
		$isNear = static fn (OsmResult $result): bool => isset($near[$result->id]);
		$far = array_slice(array_filter($results, static fn (OsmResult $result): bool => !$isNear($result)), 0, self::MAX_FAR);

		return [...array_slice(array_filter($results, $isNear), 0, self::MAX_ROWS - count($far)), ...$far];
	}

	/** The box asked first: the Comuna extent, or the area on screen when there is none. */
	private function nearest(BoundingBox $onScreen): BoundingBox {
		return ComunaExtent::forCut($this->comuna->get()->cut)?->box() ?? $onScreen;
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
	 * @param ?BoundingBox $box null for the whole country
	 * @param list<string> $without the OpenStreetMap ids to leave out
	 * @return array<string, OsmResult> by their ids
	 * @throws ServerFaultException when the service gives no usable answer
	 */
	private function ask(string $text, ?BoundingBox $box, array $without = []): array {
		try {
			$url = OsmSearchAddress::check($this->address->get());

			$cache = $this->caches->createDistributed('territorio-osm-search/');
			// Hashed, so that no key shows what was typed. Every argument that changes the request is in it.
			$key = hash('sha256', serialize([$url, func_get_args()]));
			$kept = $cache->get($key);
			if (is_array($kept)) {
				return self::read($kept);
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
					'limit' => self::MAX_RESULTS,
				] + ($box === null ? [] : [
					'viewbox' => implode(',', [$box->minLon(), $box->minLat(), $box->maxLon(), $box->maxLat()]),
					'bounded' => 1,
				]) + ($without === [] ? [] : ['exclude_place_ids' => implode(',', $without)]),
				// The policy asks for the application's own name; the centre's never leaves.
				'headers' => ['User-Agent' => sprintf(
					'Territorio/%s (+https://github.com/APS-Conecta/territorio)',
					$this->apps->getAppVersion(Application::APP_ID),
				)],
				'timeout' => self::MAX_SECONDS,
			]);
			$cache->set($key, $features, self::KEEP_SECONDS);

			return self::read($features);
		} catch (Throwable $e) {
			$this->logFailure('An OpenStreetMap search', $e);
			throw new ServerFaultException('OpenStreetMap no respondió.');
		}
	}

	/**
	 * One of the requests of a text being typed.
	 *
	 * @param bool $last asks for what LISTED_LAST names and nothing else, which is left out otherwise
	 * @return ?array<string, OsmResult> by their ids; null as {@see placeFeatures()}, which says the rest
	 */
	private function askPlaces(string $text, ?BoundingBox $box, float $until, bool &$logged, bool $last = false): ?array {
		$features = $this->placeFeatures(
			$text,
			$box,
			$until,
			$logged,
			// In a box, room for a street's pieces, and for the places the Registry holds.
			$box === null || $last ? self::MAX_ROWS : 2 * self::MAX_ROWS,
			// Photon takes `exclude` repeated and the values of `include` in one.
			$last ? '&include=' . implode(',', self::LISTED_LAST) : '&exclude=' . implode('&exclude=', self::LISTED_LAST),
		);

		return $features === null ? null : self::read($features);
	}

	/**
	 * One request to the Place search, for Chile alone.
	 *
	 * @param ?BoundingBox $box null for the whole country
	 * @param float $until when the time of the requests it is one of ends
	 * @param bool $logged whether one of them failed before, as only the first to fail is logged
	 * @param string $which the parameters that say what is asked for, written out
	 * @return ?array<mixed> the answer's features; null when it gives no usable answer
	 */
	private function placeFeatures(string $text, ?BoundingBox $box, float $until, bool &$logged, int $limit, string $which): ?array {
		try {
			$seconds = min(self::MAX_SECONDS_PLACES, $until - hrtime(true) / 1e9);
			if ($seconds < 0.001) {
				// The HTTP client counts whole milliseconds and takes 0 for no limit.
				throw new UnexpectedValueException();
			}
			return $this->features(OsmSearchAddress::check($this->address->ofPlaces()) . '/api', [
				'query' => http_build_query([
					'q' => $text,
					'countrycode' => 'CL',
					'lang' => 'es',
					// The whole line of a street.
					'geometry' => 'true',
					'limit' => $limit,
				] + ($box === null ? [] : [
					'bbox' => implode(',', [$box->minLon(), $box->minLat(), $box->maxLon(), $box->maxLat()]),
				])) . $which,
				'timeout' => $seconds,
				// It is on the suite's own network. Only this request may reach one.
				'nextcloud' => ['allow_local_address' => true],
			]);
		} catch (Throwable $e) {
			if (!$logged) {
				$this->logFailure('A Place search', $e);
				$logged = true;
			}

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

	/** @return array<string, OsmResult> by their ids */
	private static function read(array $features): array {
		return array_column(array_filter(array_map(OsmResult::read(...), $features)), null, 'id');
	}

	/** Never the message, nor the exception: the HTTP client's repeats what was typed and what was answered. */
	private function logFailure(string $what, Throwable $e): void {
		$this->logger->warning(sprintf('%s failed: %s %d', $what, $e::class, $e->getCode()));
	}
}
