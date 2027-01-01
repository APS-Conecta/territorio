<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Tests\Integration;

use OC\Memcache\ArrayCache;
use OC\Memcache\NullCache;
use OCA\Territorio\Controller\AdminSettingsController;
use OCA\Territorio\Controller\OsmSearchController;
use OCA\Territorio\Db\FeatureMapper;
use OCA\Territorio\Domain\Comuna;
use OCA\Territorio\Service\ComunaConfig;
use OCA\Territorio\Service\FeatureService;
use OCA\Territorio\Service\ImportService;
use OCA\Territorio\Service\OsmSearchAddress;
use OCA\Territorio\Service\OsmSearchPace;
use OCA\Territorio\Service\OsmSearchService;
use OCA\Territorio\Service\TaxonomyService;
use OCP\App\IAppManager;
use OCP\AppFramework\Http;
use OCP\AppFramework\Http\JSONResponse;
use OCP\Http\Client\IClient;
use OCP\Http\Client\IClientService;
use OCP\Http\Client\IResponse;
use OCP\IAppConfig;
use OCP\ICache;
use OCP\ICacheFactory;
use OCP\IConfig;
use OCP\IRequest;
use OCP\ITempManager;
use OCP\IUserManager;
use OCP\Server;
use Psr\Log\LoggerInterface;

/**
 * The searches in OpenStreetMap (ADR-0004), asked through their routes' controller: the one a person
 * runs, the one of the centre's own Place search while typing, and that of a street chosen there.
 *
 * Nothing here asks a real service: an answer is one saved by hand, or comes from a stand-in on
 * this machine, and the instance's own address is a name that never resolves (the Makefile's
 * instance-up).
 */
final class OsmSearchTest extends IntegrationTestCase {
	private const ON_SCREEN = ['south' => -33.55, 'west' => -70.61, 'north' => -33.5, 'east' => -70.56];
	private const STAFF = 'osm-search-staff';
	/** Typed where a failure could leak it into the log. */
	private const TYPED = 'Rosa Secreta 4711';
	/** The setting and its value as the suite writes them (APS-Conecta/gestion-aio#782). */
	private const KEY_PLACES_URL = 'place_search_url';
	private const PLACES = 'http://places.invalid:2322/';
	/** The corners of the line the avenue's row has while typing (testAStreetFoundWhileTypingIsOneRowWithItsWholeLine). */
	private const PICARTE = [[-39.8446214, -73.2384849], [-39.8153717, -73.2018516]];
	private const MAX_BYTES = 2 * 1024 * 1024;

	/** @var list<array{string, array<string, mixed>}> what the app asked the HTTP client for */
	private array $asked = [];
	/** @var list<int> when it did, each right after its turn */
	private array $started = [];

	/** @var ?resource the stand-in's process, while a test runs one */
	private $standIn = null;
	private string $standInAddress = '';
	private string $receivedFile = '';

	/** @var array<string, mixed> the system values a test changed, as they were */
	private array $system = [];

	private string $address = '';

	protected function setUp(): void {
		$this->address = Server::get(IAppConfig::class)->getValueString('territorio', OsmSearchService::KEY_URL);
	}

	protected function tearDown(): void {
		parent::tearDown();
		$config = Server::get(IAppConfig::class);
		$config->setValueString('territorio', OsmSearchService::KEY_URL, $this->address);
		$config->deleteKey('territorio', self::KEY_PLACES_URL);
		$config->deleteKey('territorio', ComunaConfig::KEY_CUT);
		$config->deleteKey('territorio', ComunaConfig::KEY_NAME);
		foreach ($this->system as $key => $value) {
			if ($value === null) {
				Server::get(IConfig::class)->deleteSystemValue($key);
			} else {
				Server::get(IConfig::class)->setSystemValue($key, $value);
			}
		}
		Server::get(IUserManager::class)->get(self::STAFF)?->delete();
		if ($this->standIn !== null) {
			proc_terminate($this->standIn);
			proc_close($this->standIn);
			unlink($this->receivedFile);
		}
	}

	/** @return array<string, array{?string, string}> */
	public static function boxes(): array {
		return [
			// Valdivia's row of the Comuna extents: west, south, east, north.
			'the Comuna extent' => ['14101', '-73.412,-40.032,-72.92,-39.636'],
			'the area on screen, with no Comuna' => [null, '-70.61,-33.55,-70.56,-33.5'],
		];
	}

	/** @dataProvider boxes */
	public function testTheTwoRequestsCarryTheSpecsParametersAndNoOthers(?string $cut, string $viewbox): void {
		if ($cut !== null) {
			Server::get(ComunaConfig::class)->set(Comuna::of($cut, 'Valdivia'));
		}

		$this->search('  farmacia ', self::answer([]));

		$chile = [
			'q' => 'farmacia',
			'format' => 'geocodejson',
			'addressdetails' => 1,
			'polygon_geojson' => 1,
			'countrycodes' => 'cl',
			'accept-language' => 'es',
			'limit' => 40,
		];
		self::assertSame(array_fill(0, 2, 'https://nominatim.invalid/search'), array_column($this->asked, 0));
		self::assertSame([$chile + ['viewbox' => $viewbox, 'bounded' => 1], $chile], array_column(array_column($this->asked, 1), 'query'));
	}

	/** @return array<string, array{?string, list<array<string, mixed>>, int}> the Comuna, what is found in it or on screen, and how many requests leave */
	public static function fewAndMany(): array {
		return [
			'ten rows in the Comuna' => ['14101', self::places(10), 1],
			'nine rows in the Comuna' => ['14101', self::places(9), 2],
			'eighteen results that are two streets of the Comuna' => ['14101', self::picarte(), 2],
			'ten rows on screen, with no Comuna' => [null, self::places(10), 1],
			'nine rows on screen, with no Comuna' => [null, self::places(9), 2],
		];
	}

	/** @dataProvider fewAndMany */
	public function testAllOfChileIsAskedWhenFewerThanTenRowsAreFoundNearby(?string $cut, array $found, int $requests): void {
		if ($cut !== null) {
			Server::get(ComunaConfig::class)->set(Comuna::of($cut));
		}

		$this->search('farmacia', self::answer($found));

		self::assertCount($requests, $this->asked);
	}

	/** One of Valdivia's comes in both answers. In Santiago a row says the comuna, and so does one that comes with no city. */
	public function testTheComunasRowsComeFirstAndThenTheRestOfChilesEachOnceAndWithItsCity(): void {
		Server::get(ComunaConfig::class)->set(Comuna::of('14101'));
		$saved = json_decode((string)file_get_contents(__DIR__ . '/../fixtures/osm-hospital.json'), true);

		$answer = $this->ask('hospital', $this->clients(json_encode($saved['comuna']), json_encode($saved['chile'])))->getData();

		self::assertFalse($answer['failed']);
		self::assertSame([
			['Hospital Regional de Valdivia', 'Valdivia'],
			['Clínica Alemana Valdivia', 'Valdivia'],
			['SurMédica', 'Valdivia'],
			['Hospital Militar de Santiago', 'La Reina'],
			['Hospital Base San Jose de Osorno', 'Osorno'],
			['Hospital San Borja Arriarán', 'Santiago'],
			['Hospital Carlos Van Buren', 'Valparaíso'],
			['Hospital de Paillaco', 'Paillaco'],
			['Hospital', 'San Bernardo'],
			['Hospital', 'Paine'],
		], self::namesAndCities($answer['rows']));
		self::assertSame('W128031984,W832118050,W822509761', $this->asked[1][1]['query']['exclude_place_ids']);
	}

	/** The rows of the Comuna are not lost with it. */
	public function testWhenAllOfChileAloneFailsTheComunasRowsStayAndTheAnswerSaysSo(): void {
		$answer = $this->ask('farmacia', $this->clients(self::answer(), 'no JSON'));

		self::assertSame(Http::STATUS_OK, $answer->getStatus());
		self::assertTrue($answer->getData()['failed']);
		self::assertCount(4, $answer->getData()['rows']);
	}

	/** Read from the service's side: the request names the app, and nothing of the centre. */
	public function testTheServiceReceivesTheAppsNameAndNothingOfTheCentre(): void {
		Server::get(ComunaConfig::class)->set(Comuna::of('14101', 'Valdivia'));
		$this->startStandIn('plain');

		self::assertSame(Http::STATUS_OK, $this->ask('farmacia', Server::get(IClientService::class))->getStatus());

		[$received] = $this->received();
		self::assertStringStartsWith('/plain/search?q=farmacia&format=geocodejson&', $received['uri']);
		$version = (string)simplexml_load_string((string)file_get_contents(__DIR__ . '/../../appinfo/info.xml'))->version;
		self::assertSame("Territorio/$version (+https://github.com/APS-Conecta/territorio)", $received['headers']['User-Agent']);
		self::assertSame([], array_diff(array_keys($received['headers']), ['Host', 'User-Agent', 'Accept', 'Accept-Encoding']));
	}

	public function testASavedAnswerBecomesStreetsAndPlaces(): void {
		$answer = $this->search('farmacia', self::answer());

		self::assertSame(Http::STATUS_OK, $answer->getStatus());
		self::assertEqualsWithDelta([
			[
				'street' => false,
				'name' => 'Farmacia Popular',
				'address' => 'Chacabuco 445',
				'city' => 'Valdivia',
				'subcategoryId' => $this->subcategoryIdBySlug('farmacia'),
				'lat' => -39.8128443,
				'lon' => -73.2469367,
				'bounds' => [[-39.8128443, -73.2469367], [-39.8128443, -73.2469367]],
				'line' => [],
			],
			[
				// An outline: its middle. `building=commercial` is a tag the table does not have.
				'street' => false,
				'name' => 'FARMACIA',
				'address' => 'Arturo Prat',
				'city' => 'Máfil',
				'subcategoryId' => $this->unclassifiedId(),
				'lat' => -39.66491615,
				'lon' => -72.95080795,
				'bounds' => [[-39.6649752, -72.9509019], [-39.6648571, -72.950714]],
				'line' => [],
			],
			[
				'street' => true,
				'name' => 'Avenida Ramón Picarte',
				'address' => '',
				'city' => 'Valdivia',
				'subcategoryId' => null,
				'lat' => -39.83675600,
				'lon' => -73.2115971,
				'bounds' => [[-39.8381007, -73.213264], [-39.8354113, -73.2099302]],
				'line' => [[
					[-39.8354113, -73.213264],
					[-39.8365077, -73.2119018],
					[-39.8365604, -73.2118362],
					[-39.8370134, -73.2112698],
					[-39.8370932, -73.2111637],
					[-39.8375645, -73.2105951],
					[-39.8379276, -73.2101452],
					[-39.8380133, -73.210039],
					[-39.8381007, -73.2099302],
				]],
			],
			[
				// A house number with no name is known by its address.
				'street' => false,
				'name' => '',
				'address' => 'General Lagos 1107',
				'city' => 'Valdivia',
				'subcategoryId' => $this->unclassifiedId(),
				'lat' => -39.8209719,
				'lon' => -73.2494498,
				'bounds' => [[-39.8209719, -73.2494498], [-39.8209719, -73.2494498]],
				'line' => [],
			],
		], $answer->getData()['rows'], 1e-9);
	}

	/** «Picarte»: 17 pieces of one avenue, and the other street, the 13th result, still within the ten rows. */
	public function testThePiecesOfAStreetBecomeOneRowWithOneBoxAndOneLine(): void {
		$rows = $this->search('Picarte', self::answer(self::picarte()))->getData()['rows'];

		self::assertSame(['Avenida Ramón Picarte', 'Ramón Picarte'], array_column($rows, 'name'));
		self::assertEqualsWithDelta([[-39.8443151, -73.2402639], [-39.8148883, -73.2023845]], $rows[0]['bounds'], 1e-9);
		self::assertEqualsWithDelta([-39.8296017, -73.2213242], [$rows[0]['lat'], $rows[0]['lon']], 1e-9);
		self::assertCount(17, $rows[0]['line']);
		self::assertEqualsWithDelta([[[-39.8373014, -73.2098076], [-39.8375773, -73.2095039]]], $rows[1]['line'], 1e-9);
	}

	/** Neither case nor accents tell two streets apart, and a place is no piece of the street it is called after. */
	public function testOnlyStreetsAreJoinedAndWhateverTheirCaseAndAccents(): void {
		[$street, $piece, $other] = self::picarte();
		$piece['properties']['geocoding']['name'] = 'AVENIDA RAMON PICARTE';
		$other['properties']['geocoding']['name'] = 'Arturo Prat';
		$other['geometry'] = [
			'type' => 'MultiLineString',
			'coordinates' => [$other['geometry']['coordinates'], $piece['geometry']['coordinates']],
		];
		$place = self::saying(['name' => 'Avenida Ramón Picarte']);

		$rows = $this->search('Picarte', self::answer([$street, $place, $piece, $other]))->getData()['rows'];

		self::assertSame(['Avenida Ramón Picarte', 'Avenida Ramón Picarte', 'Arturo Prat'], array_column($rows, 'name'));
		self::assertSame([true, false, true], array_column($rows, 'street'));
		self::assertSame([2, 0, 2], array_map(count(...), array_column($rows, 'line')));
	}

	/** @return array<string, array{bool}> */
	public static function searches(): array {
		return ['when a person asks' => [false], 'while typing' => [true]];
	}

	/**
	 * A name is another street in each city, and in each comuna of Santiago, whose city is «Santiago» for all. With no
	 * city and no comuna, it is another in each province.
	 *
	 * @dataProvider searches
	 */
	public function testAStreetIsJoinedWithinTheCityItsRowSays(bool $typing): void {
		$this->placesAt(self::PLACES);
		$piece = static function (int $id, string $name, array $where, array $line) use ($typing): array {
			$said = ['osm_type' => $typing ? 'W' : 'way', 'osm_id' => $id, 'osm_key' => 'highway', 'osm_value' => 'residential', 'type' => 'street', 'name' => $name] + $where;

			return ['properties' => $typing ? $said : ['geocoding' => $said], 'geometry' => ['type' => 'LineString', 'coordinates' => $line]];
		};
		$pieces = [
			$piece(1, 'Arturo Prat', ['district' => 'La Florida', 'city' => 'Santiago'], [[-70.598, -33.522], [-70.596, -33.521]]),
			$piece(2, 'Arturo Prat', ['district' => 'San Miguel', 'city' => 'Santiago'], [[-70.652, -33.496], [-70.651, -33.495]]),
			$piece(3, 'ARTURO PRAT', ['district' => 'LA FLORIDA', 'city' => 'Santiago'], [[-70.596, -33.521], [-70.593, -33.519]]),
			$piece(4, 'Arturo Prat', ['district' => 'Centro', 'city' => 'La Unión'], [[-73.084, -40.294], [-73.082, -40.293]]),
			$piece(5, 'Arturo Prat', ['district' => 'Villa Prat', 'city' => 'La Union'], [[-73.082, -40.293], [-73.080, -40.291]]),
			$piece(6, 'Arturo Prat', ['county' => 'Provincia del Tamarugal'], [[-69.330, -20.492], [-69.328, -20.491]]),
			$piece(7, 'Arturo Prat', ['county' => 'Provincia de Magallanes'], [[-70.910, -53.164], [-70.908, -53.163]]),
			$piece(8, 'Arturo Prat', ['county' => 'Provincia del Tamarugal'], [[-69.328, -20.491], [-69.326, -20.490]]),
		];

		$found = self::answer($pieces);

		$rows = $this->ask('Prat', $this->clients($found, $found, $found, self::answer([])), typing: $typing)->getData()['rows'];

		self::assertSame([
			['Arturo Prat', 'La Florida', [[-33.522, -70.598], [-33.519, -70.593]], [[[-33.522, -70.598], [-33.521, -70.596]], [[-33.521, -70.596], [-33.519, -70.593]]]],
			['Arturo Prat', 'San Miguel', [[-33.496, -70.652], [-33.495, -70.651]], [[[-33.496, -70.652], [-33.495, -70.651]]]],
			['Arturo Prat', 'La Unión', [[-40.294, -73.084], [-40.291, -73.080]], [[[-40.294, -73.084], [-40.293, -73.082]], [[-40.293, -73.082], [-40.291, -73.080]]]],
			['Arturo Prat', 'Provincia del Tamarugal', [[-20.492, -69.330], [-20.490, -69.326]], [[[-20.492, -69.330], [-20.491, -69.328]], [[-20.491, -69.328], [-20.490, -69.326]]]],
			['Arturo Prat', 'Provincia de Magallanes', [[-53.164, -70.910], [-53.163, -70.908]], [[[-53.164, -70.910], [-53.163, -70.908]]]],
		], array_map(static fn (array $row): array => [$row['name'], $row['city'], $row['bounds'], $row['line']], $rows));
	}

	/** Spec #467's table from OpenStreetMap tags to Subcategories. */
	public function testEachTagOfTheTableIsFiledUnderItsSubcategory(): void {
		$table = [
			'amenity=pharmacy' => 'salud/farmacia',
			'amenity=hospital' => 'salud/establecimiento',
			'amenity=clinic' => 'salud/establecimiento',
			'amenity=doctors' => 'salud/establecimiento',
			'amenity=school' => 'educacion/colegio',
			'amenity=kindergarten' => 'educacion/jardin_infantil',
			'leisure=park' => 'deporte_recreacion/plaza',
			'leisure=garden' => 'deporte_recreacion/plaza',
			'leisure=playground' => 'deporte_recreacion/plaza',
			'place=square' => 'deporte_recreacion/plaza',
			'leisure=pitch' => 'deporte_recreacion/multicancha',
			'amenity=police' => 'seguridad/carabineros',
			'amenity=fire_station' => 'seguridad/bomberos',
			'amenity=recycling' => 'medioambiente/punto_limpio',
			'amenity=community_centre' => 'organizacion_social/centro_comunitario',
			'amenity=townhall' => 'servicio_publico/municipalidad',
			'amenity=place_of_worship' => 'religion/iglesia',
			'amenity=marketplace' => 'comercio_economia/feria',
			'highway=bus_stop' => 'movilidad_transporte/paradero',
			'shop=bakery' => 'sin_clasificar/otro',
		];

		$index = Server::get(TaxonomyService::class)->subcategoryIndex();
		$filed = [];
		foreach (array_keys($table) as $tag) {
			[$key, $value] = explode('=', $tag);
			$rows = $this->search('x', self::answer([self::saying(['osm_key' => $key, 'osm_value' => $value])]))->getData()['rows'];
			$pair = $index[$rows[0]['subcategoryId']];
			$filed[$tag] = $pair['category'] . '/' . $pair['subcategory'];
		}

		self::assertSame($table, $filed);
	}

	/** An administrator may have taken the Subcategory out of the taxonomy. */
	public function testATagWhoseSubcategoryIsGoneIsUnclassified(): void {
		$taxonomy = $this->createStub(TaxonomyService::class);
		$taxonomy->method('subcategoryIds')->willReturn(
			array_diff_key(Server::get(TaxonomyService::class)->subcategoryIds(), ['salud/farmacia' => true]),
		);

		$rows = $this->search('farmacia', self::answer([self::saying()]), $taxonomy)->getData()['rows'];

		self::assertSame([$this->unclassifiedId()], array_column($rows, 'subcategoryId'));
	}

	/** Made by hand, since no saved answer holds one: a postcode has no OpenStreetMap object behind it. */
	public function testWhatIsNoObjectOrHasNoPositionIsDroppedBeforeTheCutToTen(): void {
		$postcode = self::saying(['name' => '5100861', 'type' => 'postcode']);
		unset($postcode['properties']['geocoding']['osm_type'], $postcode['properties']['geocoding']['osm_id']);
		$nowhere = ['geometry' => ['type' => 'Point', 'coordinates' => ['-73.2', null]]] + self::saying();

		$rows = $this->search('5100861', self::answer([$postcode, $nowhere, 'text', ...self::places(11)]))->getData()['rows'];

		self::assertSame(array_map(static fn (int $n): string => "Farmacia $n", range(1, 10)), array_column($rows, 'name'));
	}

	public function testASearchRepeatedAfterItsPlaceWasSavedLeavesThatPlaceOut(): void {
		[$pharmacy, $commerce, $street, $number] = $this->search('farmacia', self::answer())->getData()['rows'];
		$this->place($pharmacy['name'], [
			'subcategoryId' => $pharmacy['subcategoryId'],
			'geometry' => ['type' => 'Point', 'coordinates' => [$pharmacy['lon'], $pharmacy['lat']]],
		]);

		$rows = $this->search('farmacia', self::answer())->getData()['rows'];

		self::assertSame([$commerce, $street, $number], $rows);
	}

	/** @return array<string, array{array<string, mixed>, bool, bool}> how far north of the result a Place is, whether it is Retired and whether the result shows */
	public static function records(): array {
		return [
			'100 m away' => [self::north(100), false, false],
			'just under 200 m away' => [self::north(199.5), false, false],
			'just over 200 m away' => [self::north(200.5), false, true],
			'300 m away' => [self::north(300), false, true],
			'Retired, 100 m away' => [self::north(100), true, true],
			'with no coordinate' => [['geometry' => null], false, true],
		];
	}

	/** @dataProvider records */
	public function testAPlaceTheRegistryHoldsNearbyUnderTheSameNameIsLeftOut(array $where, bool $retired, bool $shown): void {
		$id = $this->place('FÁRMACIA  popular', $where);
		if ($retired) {
			Server::get(FeatureService::class)->retire($id);
		}

		$rows = $this->search('farmacia', self::answer([self::saying()]))->getData()['rows'];

		self::assertSame($shown ? ['Farmacia Popular'] : [], array_column($rows, 'name'));
	}

	public function testOnlyThePlaceOfThatNameIsLeftOutAndBeforeTheCutToTen(): void {
		$this->place('Farmacia 1', self::north(0));

		$rows = $this->search('farmacia', self::answer(self::places(11)))->getData()['rows'];

		self::assertSame(array_map(static fn (int $n): string => "Farmacia $n", range(2, 11)), array_column($rows, 'name'));
	}

	public function testAPlaceTheRegistryHoldsIsLeftOutOfAllOfChilesAnswerToo(): void {
		$this->place('Farmacia 1', self::north(0));

		$rows = $this->ask('farmacia', $this->clients(self::answer([]), self::answer(self::places(2))))->getData()['rows'];

		self::assertSame(['Farmacia 2'], array_column($rows, 'name'));
	}

	/** A street is gone to and never added, so a record of its name hides nothing. */
	public function testAStreetIsShownWhateverTheRegistryHolds(): void {
		$street = self::saying(['type' => 'street']);
		$this->place('Farmacia Popular', self::north(0));

		self::assertCount(1, $this->search('farmacia', self::answer([$street]))->getData()['rows']);
	}

	/** A Boundary feature is on no screen: what it hid could be found nowhere. */
	public function testABoundaryFeatureOfTheSameNameHidesNothing(): void {
		$this->datasets[] = 'osm-search-boundaries';
		$line = ['type' => 'LineString', 'coordinates' => [[-73.2469367, -39.8128443], [-73.2469367, -39.8138443]]];
		Server::get(ImportService::class)->importFile(json_encode(['type' => 'FeatureCollection', 'features' => [
			['type' => 'Feature', 'properties' => ['id' => 'way/1', 'name' => 'Farmacia Popular'], 'geometry' => $line],
		]], JSON_THROW_ON_ERROR), 'datos.geojson', 'osm-search-boundaries', boundary: true);

		self::assertCount(1, $this->search('farmacia', self::answer([self::saying()]))->getData()['rows']);
	}

	/** @return array<string, array{string}> */
	public static function failures(): array {
		return [
			'refused' => ['refused'],
			'redirected' => ['redirect'],
			'one byte over the limit' => ['padded/' . (self::MAX_BYTES + 1)],
			'not JSON' => ['text'],
			'JSON of something else' => ['other'],
		];
	}

	/** @dataProvider failures */
	public function testAFailureGivesOnePlainErrorAndLogsNothingTyped(string $how): void {
		$this->startStandIn($how);

		$this->assertFailsQuietly();

		self::assertCount(1, $this->received(), 'a redirect was followed, or a failure asked twice');
	}

	public function testAnAnswerOfExactlyTheLimitIsRead(): void {
		$this->startStandIn('padded/' . self::MAX_BYTES);

		$answer = $this->ask('farmacia', Server::get(IClientService::class));

		self::assertCount(4, $answer->getData()['rows'] ?? []);
	}

	/** The connection is taken and nothing is ever answered. */
	public function testAServiceThatStaysSilentIsGivenUpOnAfterTenSeconds(): void {
		$silent = stream_socket_server('tcp://127.0.0.1:0');
		$this->pointAt('http://' . stream_socket_get_name($silent, false));

		$start = hrtime(true);
		$this->assertFailsQuietly();
		$seconds = (hrtime(true) - $start) / 1e9;

		fclose($silent);
		self::assertGreaterThan(9.5, $seconds);
		self::assertLessThan(15, $seconds);
	}

	/** ADR-0004: the service's policy counts all the application's users together. */
	public function testTwoSearchesAtOnceLeaveASecondApartWithNoMemoryCache(): void {
		$this->startStandIn('ten');

		$searches = $this->results($this->atOnce(2));

		self::assertSame([false, false], array_column($searches, 'memoryCache'));
		self::assertSame([Http::STATUS_OK, Http::STATUS_OK], array_column($searches, 'status'));
		self::assertCount(2, $this->received());
		self::assertASecondApart(array_column($searches, 'started'));
	}

	public function testTheTwoRequestsOfOneSearchLeaveASecondApart(): void {
		$this->ask('farmacia', $this->clients(self::answer()), pace: Server::get(OsmSearchPace::class));

		self::assertCount(2, $this->started);
		self::assertASecondApart($this->started);
	}

	/** Eight turns do not fit in the five seconds a search may wait. */
	public function testASearchThatFindsTheQueueTooLongFailsAtOnce(): void {
		$this->startStandIn('ten');

		$searches = $this->results($this->atOnce(8));

		$refused = array_filter($searches, static fn (array $search): bool => $search['status'] !== Http::STATUS_OK);
		self::assertNotEmpty($refused);
		foreach ($refused as $search) {
			self::assertSame('OpenStreetMap no respondió.', $search['message']);
			self::assertNull($search['started']);
		}
		// Only the quickest: one that wakes too late for its turn is refused after its wait.
		self::assertLessThan(2, min(array_column($refused, 'seconds')));
		$left = array_column(array_diff_key($searches, $refused), 'started');
		self::assertCount(count($left), $this->received());
		self::assertASecondApart($left);
	}

	/** A busy machine can keep a process from running when its turn comes. */
	public function testASearchThatSleepsThroughItsTurnWaitsForAnother(): void {
		$this->startStandIn('ten');
		$searches = $this->atOnce(2);
		$read = array_column($searches, 'output');
		self::assertSame(1, stream_select($read, $write, $except, 30), 'both left at once');

		// The first has been answered and the second waits: it is stopped until a third has left after its turn.
		foreach ($searches as $search) {
			proc_terminate($search['process'], SIGSTOP);
		}
		$this->ask('farmacia', $this->clients(self::answer(self::places(10))), pace: Server::get(OsmSearchPace::class));
		foreach ($searches as $search) {
			proc_terminate($search['process'], SIGCONT);
		}

		self::assertASecondApart([...$this->started, ...array_column($this->results($searches), 'started')]);
	}

	/** @return array<string, array{int, int, int}> */
	public static function keptTurns(): array {
		return [
			'further off than a search waits' => [5_500_000_000, Http::STATUS_INTERNAL_SERVER_ERROR, 0],
			// The clock starts again with the machine, and the file may outlive it.
			'from before the machine started' => [3_600_000_000_000, Http::STATUS_OK, 1],
		];
	}

	/** @dataProvider keptTurns */
	public function testANextTurnThatIsFarOffHoldsNobody(int $ahead, int $status, int $asked): void {
		$folder = (string)Server::get(ITempManager::class)->getTemporaryFolder();
		$this->ask('farmacia', $this->clients(self::answer(self::places(10))), pace: $this->paceIn($folder));
		[$file] = glob("$folder/*");
		file_put_contents($file, sprintf('%020d', hrtime(true) + $ahead));
		$this->asked = [];

		$start = hrtime(true);
		$answer = $this->ask('farmacia', $this->clients(self::answer(self::places(10))), pace: $this->paceIn($folder));

		self::assertLessThan(1, (hrtime(true) - $start) / 1e9);
		self::assertSame($status, $answer->getStatus());
		self::assertCount($asked, $this->asked);
	}

	public function testASearchThatCannotTakeATurnNeverLeaves(): void {
		$answer = $this->ask('farmacia', $this->clients(self::answer()), pace: $this->paceIn('/no-such-folder'));

		self::assertSame(['message' => 'OpenStreetMap no respondió.'], $answer->getData());
		self::assertSame([], $this->asked);
	}

	public function testARepeatedSearchIsAnsweredFromTheCacheForADay(): void {
		$cache = new class() extends ArrayCache {
			/** @var list<int> */
			public array $seconds = [];

			public function set($key, $value, $ttl = 0) {
				$this->seconds[] = $ttl;

				return parent::set($key, $value, $ttl);
			}
		};
		$first = $this->ask('farmacia', $this->clients(self::answer()), caches: $this->caches($cache));

		// A kept answer needs no turn.
		$again = $this->ask('farmacia', $this->clients(self::answer()), caches: $this->caches($cache), pace: $this->paceIn('/no-such-folder'));

		self::assertCount(4, $first->getData()['rows']);
		self::assertSame($first->getData(), $again->getData());
		self::assertCount(2, $this->asked);
		self::assertSame([86400, 86400], $cache->seconds);

		$this->ask('hospital', $this->clients(self::answer()), caches: $this->caches($cache));
		self::assertCount(4, $this->asked, 'another text');
		$this->ask('farmacia', $this->clients(self::answer()), body: ['south' => -33.6], caches: $this->caches($cache));
		self::assertCount(5, $this->asked, 'another area, and all of Chile without the same results');
		$this->ask('farmacia', $this->clients(self::answer(self::places(1))), body: ['south' => -33.7], caches: $this->caches($cache));
		self::assertCount(7, $this->asked, 'another area, and all of Chile without other results');
		$this->pointAt('https://other.invalid');
		$this->ask('farmacia', $this->clients(self::answer()), caches: $this->caches($cache));
		self::assertCount(9, $this->asked, 'another service');
	}

	/** What is kept is the service's answer, not the rows made from it. */
	public function testAKeptAnswerIsReadAnew(): void {
		$caches = $this->caches(new ArrayCache());
		$taxonomy = $this->createStub(TaxonomyService::class);
		$taxonomy->method('subcategoryIds')->willReturn(['sin_clasificar/otro' => 1]);
		$answer = self::answer([self::saying()]);

		$before = $this->ask('farmacia', $this->clients($answer), $taxonomy, caches: $caches);
		$after = $this->ask('farmacia', $this->clients($answer), caches: $caches);

		self::assertSame([1], array_column($before->getData()['rows'], 'subcategoryId'));
		self::assertSame([$this->subcategoryIdBySlug('farmacia')], array_column($after->getData()['rows'], 'subcategoryId'));
		self::assertCount(2, $this->asked);
	}

	public function testAFailedSearchIsAskedAgain(): void {
		$caches = $this->caches(new ArrayCache());
		foreach (['refused', 'other'] as $already => $how) {
			$this->startStandIn($how);
			foreach ([1, 2] as $time) {
				$answer = $this->ask('farmacia', Server::get(IClientService::class), caches: $caches);

				self::assertSame(Http::STATUS_INTERNAL_SERVER_ERROR, $answer->getStatus());
				self::assertCount(2 * $already + $time, $this->received(), $how);
			}
		}
	}

	/** @return array<string, array{?string, array<string, float>, string, string}> */
	public static function boxesWhileTyping(): array {
		return [
			'the Comuna extent' => ['14101', [], '-73.412,-40.032,-72.92,-39.636', '-74.412,-41.032,-71.92,-38.636'],
			'the area on screen, with no Comuna' => [null, [], '-70.61,-33.55,-70.56,-33.5', '-71.61,-34.55,-69.56,-32.5'],
			// Photon refuses a box past the edges of the world.
			'the whole world on screen' => [null, ['south' => -89.5, 'west' => -180, 'north' => 90, 'east' => 179.5], '-180,-89.5,179.5,90', '-180,-90,180,90'],
		];
	}

	/** @dataProvider boxesWhileTyping */
	public function testTypingAsksForTheComunaThenAroundItThenForChileAndLastForStopsAndCarParks(?string $cut, array $onScreen, string $box, string $wider): void {
		if ($cut !== null) {
			Server::get(ComunaConfig::class)->set(Comuna::of($cut, 'Valdivia'));
		}
		$this->placesAt(self::PLACES);

		$this->ask('  farm ', $this->clients(self::answer([])), body: $onScreen, typing: true);

		$chile = 'q=farm&countrycode=CL&lang=es&geometry=true';
		$without = '&exclude=osm.highway.bus_stop&exclude=osm.public_transport.platform&exclude=osm.public_transport.stop_position'
			. '&exclude=osm.amenity.parking&exclude=osm.amenity.parking_entrance&exclude=osm.highway.service'
			. '&exclude=osm.highway.footway&exclude=osm.highway.path&exclude=osm.highway.steps';
		$alone = '&include=osm.highway.bus_stop,osm.public_transport.platform,osm.public_transport.stop_position,osm.amenity.parking,'
			. 'osm.amenity.parking_entrance,osm.highway.service,osm.highway.footway,osm.highway.path,osm.highway.steps';
		self::assertSame(array_fill(0, 4, 'http://places.invalid:2322/api'), array_column($this->asked, 0));
		self::assertSame([
			"$chile&limit=20&bbox=$box$without",
			"$chile&limit=20&bbox=$wider$without",
			"$chile&limit=10$without",
			"$chile&limit=10&bbox=$box$alone",
		], array_map(urldecode(...), array_column(array_column($this->asked, 1), 'query')));
	}

	/** @return array<string, array{string, list<array{string, string, string, string}>}> each row's name, address, city and Subcategory, «calle» for a street */
	public static function typed(): array {
		$hospital = 'salud/establecimiento';
		$pharmacy = 'salud/farmacia';
		$school = 'educacion/colegio';
		$busStop = 'movilidad_transporte/paradero';
		$other = 'sin_clasificar/otro';

		return [
			'farm' => ['farm', [
				['Farmacias del Dr. Simi', 'Avenida Ramón Picarte 2661', 'Valdivia', $pharmacy],
				['Farmacia Prat', 'Letelier 236', 'Valdivia', $pharmacy],
				['Farmacia Popular', 'Chacabuco 445', 'Valdivia', $pharmacy],
				['Farmacias Ahumada', 'Avenida Ramón Picarte 442', 'Valdivia', $pharmacy],
				['Farmacia K-Sol', 'Avenida Ramón Picarte 2621', 'Valdivia', $pharmacy],
				['Farmacia Municipal Zona Sur Dr. Carlos Lorca Tobar', 'Avenida Ramón Picarte 2582', 'Valdivia', $pharmacy],
				['Farmacias del Dr. Simi', 'Montes Claros', 'Valdivia', $pharmacy],
				['Farma', 'Maipú', 'Penco', $pharmacy],
				['Farmacéutica J. Mendoza', '', 'Coronel', 'calle'],
				['Farmacias del Dr. Simi', "Avenida Libertador Bernardo O'Higgins", 'Santiago', $pharmacy],
			]],
			// One avenue in eight pieces, the country's three, and then the Comuna's bus stops.
			'picar' => ['picar', [
				['Avenida Ramón Picarte', '', 'Valdivia', 'calle'],
				['Picaro', 'Avenida Vitacura', 'Las Condes', $other],
				['Picaro', 'Avenida Vitacura', 'Las Condes', $other],
				['Picarquín', '', 'Mostazal', $other],
				['P76 - Picarte / Fuentes - Baquedano', 'Avenida Ramón Picarte', 'Valdivia', $busStop],
				['P73 - Picarte / Pedro Montt', 'Avenida Ramón Picarte', 'Valdivia', $busStop],
				['P71 - Picarte / Condell', 'Avenida Ramón Picarte', 'Valdivia', $busStop],
				['P817 - Picarte / René Schneider', 'Avenida Ramón Picarte', 'Valdivia', $busStop],
				['P79 - Picarte / Huemul', 'Avenida Ramón Picarte', 'Valdivia', $busStop],
				['P84 - Picarte / Carlos Hilker', 'Avenida Ramón Picarte', 'Valdivia', $busStop],
			]],
			// The three answers hold it.
			'general lagos 1107' => ['general lagos 1107', [['', 'General Lagos 1107', 'Valdivia', $other]]],
			// The Comuna's hostel, «Hostal», is a loose match. No bus stop and no car park.
			'hospital' => ['hospital', [
				['Hospital Regional de Valdivia', 'Santiago Bueras 1003', 'Valdivia', $hospital],
				['Hospital Clínico Veterinario UACH', 'Hospital Veterinario UACH', 'Valdivia', $other],
				['Potreros Hospital Veterinario', '', 'Valdivia', $other],
				['Potreros Ex-Hospital veterinario', '', 'Valdivia', $other],
				['Registro Civil SO Hospital Valdivia', 'Santiago Bueras', 'Valdivia', $other],
				['Ex Hospital Veterinario e Instituto de Ciencia Animal', 'Avenida Zoltan Nagy Yantstsky', 'Valdivia', $other],
				['Escuela Hospitalaria Valdivia', 'Tornagaleones', 'Valdivia', $school],
				['Hospital', 'Viana', 'Viña del Mar', $other],
				['Hospital', '', 'Paine', $other],
				['Hospital', '', 'Cabildo', $other],
			]],
			'hospital alt' => ['hospital alt', [
				['Hospital de Panguipulli', 'Sor Mercedes 342', 'Panguipulli', $hospital],
				['Hospital Padre Bernabé de Lucerna, Panguipulli', 'Sor Mercedes', 'Panguipulli', $hospital],
				['Hospital Alto Hospicio', 'Alemania 3240', 'Alto Hospicio', $hospital],
				['Hospital Sótero del Río', 'Avenida Concha y Toro', 'Puente Alto', $other],
				['Hospital Las Higueras', 'Avenida Alto Horno 777', 'Talcahuano', $hospital],
				['Hospital alt. 1618', 'Carlos Haverbeck', 'Valdivia', $busStop],
			]],
			'hospital osorno' => ['hospital osorno', [
				['Hospital Base San Jose de Osorno', 'Guillermo Bühler 1765', 'Osorno', $hospital],
				['Registro Civil SO Hospital Osorno', 'Guillermo Buhler 1765', 'Osorno', $other],
				['Escuela Hospitalaria - Hospital Base San José de Osorno', 'Avenida Guillermo Bühler', 'Osorno', $school],
				['Hospital Cruz del Norte', 'Avenida Osorno', 'María Elena', $hospital],
			]],
			'hospital de quilp' => ['hospital de quilp', [
				['Hospital de Quilpué', 'San Martín 1270', 'Quilpué', $hospital],
				['Hospital de Quilpué - Unidad de Salud Mental', 'Serrano 1060', 'Quilpué', $hospital],
			]],
			// The city comes after the streets of its name nearby. OpenStreetMap has it twice, once with its province alone.
			'punta arenas' => ['punta arenas', [
				['Hospedaje Punta Arenas', 'Perú 654', 'Valdivia', $other],
				['Punta Arenas', '', 'Osorno', 'calle'],
				['Punta Arenas', '', 'Temuco', 'calle'],
				['Punta Arenas', '', 'Río Negro', 'calle'],
				['Plaza Punta Arenas', '', 'Río Negro', $other],
				['Punta Arenas', '', 'Punta Arenas', $other],
				['Punta Arenas', '', 'Provincia de Magallanes', $other],
				['Punta Arenas', '', 'Ancud', $other],
			]],
			// No word begins like that: the loose matches.
			'farmasia' => ['farmasia', [
				['FARMACIA', 'Arturo Prat', 'Máfil', $other],
				['Farmavida', 'Patricio Lynch 183', 'Freire', $pharmacy],
				['farmas', 'Blanco Encalada 476', 'Pitrufquén', $pharmacy],
				['Farmacia', 'Vilama 425E', 'San Pedro de Atacama', $pharmacy],
				['Farmacia', 'Avenida María Rozas Velásquez', 'Quinta Normal', $pharmacy],
				['Farmacia', 'Avenida Alessandri', 'Viña del Mar', $pharmacy],
			]],
		];
	}

	/** @dataProvider typed */
	public function testTheNearestRowsComeFirstAndThenTheCountrysEachWithItsCity(string $text, array $expected): void {
		$index = Server::get(TaxonomyService::class)->subcategoryIndex();

		$rows = $this->type($text, ...self::photon($text))->getData()['rows'];

		self::assertSame($expected, array_map(static fn (array $row): array => [
			$row['name'],
			$row['address'],
			$row['city'],
			$row['street'] ? 'calle' : $index[$row['subcategoryId']]['category'] . '/' . $index[$row['subcategoryId']]['subcategory'],
		], $rows));
	}

	/** In Santiago the service's city is «Santiago» for every comuna. La Florida's extent reaches into two of its neighbours. */
	public function testInSantiagoARowSaysTheComuna(): void {
		$rows = $this->type('hospital', ...self::photon('hospital', 'photon-la-florida.json'))->getData()['rows'];

		self::assertSame([
			['Hospital Doctor Luis Tisné', 'Peñalolén'],
			['Hospital Clínico Metropolitano de La Florida Doctora Eloísa Díaz Insunza', 'La Florida'],
			['Hospital Clinico Veterinario', 'La Florida'],
			['Hospital Josefina Martínez', 'Puente Alto'],
			['Escuela Hospitalaria Doctora Eloisa Diaz Insunza', 'La Florida'],
			['Hospital', 'Viña del Mar'],
			['Hospital', 'Paine'],
			['Hospitales', 'Independencia'],
			['Hospital', 'Cabildo'],
			['Hospital Las Higueras', 'Talcahuano'],
		], self::namesAndCities($rows));
	}

	/** Greater Santiago's own Puente Alto and San Bernardo sometimes come with a district and no city. */
	public function testARowWithNoCitySaysItsDistrict(): void {
		[, , $chile] = self::photon('hospital alt');

		$rows = $this->type('hospital peral', self::answer([]), self::answer([]), $chile, self::answer([]))->getData()['rows'];

		self::assertSame([['Hospital Psiquiatrico El Peral', 'Puente Alto']], self::namesAndCities($rows));
	}

	public function testWordsFitInAnyOrderWithoutAccentsOrCapitals(): void {
		$rows = $this->type('OSORNÓ, base hospitál', ...self::photon('hospital osorno'))->getData()['rows'];

		self::assertSame([
			['Hospital Base San Jose de Osorno', 'Osorno'],
			['Escuela Hospitalaria - Hospital Base San José de Osorno', 'Osorno'],
		], self::namesAndCities($rows));
	}

	/** An access road and a footway of one name, after the place they lead to. */
	public function testWhatIsListedLastIsOneRowPerStreetToo(): void {
		$rows = $this->type('veterinario uach', ...self::photon('hospital'))->getData()['rows'];

		self::assertSame([
			['Hospital Clínico Veterinario UACH', 'Valdivia'],
			['Hospital Veterinario UACH', 'Valdivia'],
		], self::namesAndCities($rows));
	}

	public function testABusStopTypedInFullIsListedWithNoLooseMatch(): void {
		$rows = $this->type('hospital alt 1618', ...self::photon('hospital alt'))->getData()['rows'];

		self::assertSame([['Hospital alt. 1618', 'Valdivia']], self::namesAndCities($rows));
	}

	/** @return array<string, array{int, string, list<array{string, string}>}> the request that fails, the text, and the rows left */
	public static function oneFailure(): array {
		$around = [['Punta Arenas', 'Osorno'], ['Punta Arenas', 'Temuco'], ['Punta Arenas', 'Río Negro'], ['Plaza Punta Arenas', 'Río Negro']];
		$guesthouse = ['Hospedaje Punta Arenas', 'Valdivia'];
		$chile = [['Punta Arenas', 'Punta Arenas'], ['Punta Arenas', 'Provincia de Magallanes'], ['Punta Arenas', 'Ancud']];

		return [
			// The wider box holds the Comuna's too.
			"the Comuna's" => [0, 'punta arenas', [...$around, $guesthouse, ...$chile]],
			"the wider box's" => [1, 'punta arenas', [$guesthouse, ...$chile]],
			"the country's" => [2, 'punta arenas', [$guesthouse, ...$around]],
			'the last' => [3, 'hospital alt', [
				['Hospital de Panguipulli', 'Panguipulli'],
				['Hospital Padre Bernabé de Lucerna, Panguipulli', 'Panguipulli'],
				['Hospital Alto Hospicio', 'Alto Hospicio'],
				['Hospital Sótero del Río', 'Puente Alto'],
				['Hospital Las Higueras', 'Talcahuano'],
			]],
		];
	}

	/** @dataProvider oneFailure */
	public function testARequestThatFailsLosesItsOwnRowsAlone(int $failed, string $text, array $expected): void {
		$answers = self::photon($text);
		$answers[$failed] = 'no JSON';

		[$answer, $logged] = $this->logging(fn (): JSONResponse => $this->type($text, ...$answers));

		self::assertSame(1, substr_count($logged, 'A Place search failed'));
		self::assertStringNotContainsString($text, $logged);
		self::assertSame(Http::STATUS_OK, $answer->getStatus());
		self::assertSame($expected, self::namesAndCities($answer->getData()['rows']));
	}

	/** Eight pieces of the avenue, whose corners are those of all of them. */
	public function testAStreetFoundWhileTypingIsOneRowWithItsWholeLine(): void {
		$avenue = $this->type('picar', ...self::photon('picar'))->getData()['rows'][0];

		self::assertSame([3, 4, 3, 3, 5, 2, 8, 2], array_map(count(...), $avenue['line']));
		self::assertEqualsWithDelta([[-39.8446214, -73.2384849], [-39.8153717, -73.2018516]], $avenue['bounds'], 1e-9);
	}

	/** The wider box's answer and the country's repeat a piece the Comuna's gave: the street's line has it once. */
	public function testAPieceInEveryAnswerIsDrawnOnce(): void {
		[$comuna] = self::photon('picar');

		$rows = $this->type('picar', $comuna, $comuna, $comuna, self::answer([]))->getData()['rows'];

		self::assertSame([8], array_map(count(...), array_column($rows, 'line')));
	}

	public function testAPlaceTheRegistryHoldsIsLeftOutWhileTyping(): void {
		$this->place('Farmacia Popular', self::north(0));

		$names = array_column($this->type('farm', ...self::photon('farm'))->getData()['rows'], 'name');

		self::assertNotContains('Farmacia Popular', $names);
		// Its place goes to the Comuna's eighth, and the country keeps its three.
		self::assertSame([10, 'Farmax 741', 'Farma'], [count($names), $names[6], $names[7]]);
	}

	/** It is under «En tu mapa»: the loose matches would only hide it. */
	public function testWhenTheRegistryHoldsAllThatFitsNothingLooseIsListed(): void {
		$this->place('Farmacia Popular', self::north(0));

		self::assertSame([], $this->type('farmacia popular', ...self::photon('farm'))->getData()['rows']);
	}

	public function testWithNoPlaceSearchNobodyIsAskedWhileTyping(): void {
		$answer = $this->ask('farm', $this->clients(self::answer()), typing: true);

		self::assertSame(Http::STATUS_SERVICE_UNAVAILABLE, $answer->getStatus());
		self::assertSame(['message' => 'unavailable'], $answer->getData());
		self::assertSame([], $this->asked);
	}

	/** «Dirección del servicio» is the one switch of both searches. */
	public function testWithTheSearchOffNobodyIsAskedWhileTyping(): void {
		$this->settings()->saveOsmSearch('');

		self::assertSame(Http::STATUS_UNPROCESSABLE_ENTITY, $this->type('farm', self::answer())->getStatus());
		self::assertSame([], $this->asked);
	}

	/** Nextcloud refuses a local address, and lets the Place search alone reach one. */
	public function testOnlyThePlaceSearchMayBeAtALocalAddress(): void {
		$address = $this->standIn('plain');
		$this->setSystemValue('allow_local_remote_servers', false);
		Server::get(IAppConfig::class)->setValueString('territorio', OsmSearchService::KEY_URL, $address);
		$this->placesAt($address);

		self::assertSame(Http::STATUS_INTERNAL_SERVER_ERROR, $this->ask('farmacia', Server::get(IClientService::class))->getStatus());
		self::assertSame(Http::STATUS_OK, $this->ask('farmacia', Server::get(IClientService::class), typing: true)->getStatus());

		self::assertSame(
			array_fill(0, 4, '/plain/api?q=farmacia'),
			array_map(static fn (array $received): string => strtok($received['uri'], '&'), $this->received()),
		);
	}

	/** @dataProvider failures */
	public function testAFailureWhileTypingIsOneWordAndLogsNothingTyped(string $how): void {
		$this->placesAt($this->standIn($how));

		$this->assertFailsQuietly(typing: true);

		self::assertCount(3, $this->received(), 'a redirect was followed, or the stops were asked for after three failures');
	}

	/** Three for each request, and none is sent once the six of the text are over. */
	public function testAPlaceSearchThatStaysSilentIsGivenUpOnAfterSixSeconds(): void {
		$silent = stream_socket_server('tcp://127.0.0.1:0');
		$this->placesAt('http://' . stream_socket_get_name($silent, false));

		$start = hrtime(true);
		$this->assertFailsQuietly(typing: true);
		$seconds = (hrtime(true) - $start) / 1e9;

		fclose($silent);
		self::assertGreaterThan(5.5, $seconds);
		self::assertLessThan(8, $seconds);
	}

	/** The Comuna's quarters are asked where the answer is full, and so on: no quarter of the others is. */
	public function testAStreetChosenWhileTypingIsGivenWholeFromTheQuartersOfEachFullAnswer(): void {
		Server::get(ComunaConfig::class)->set(Comuna::of('14101', 'Valdivia'));
		$answers = self::wholeStreet('Avenida Ramón Picarte');

		$row = $this->choose('AVENIDA RAMON PICARTE', 'Valdivia', self::PICARTE, ...$answers)->getData()['row'];

		$lines = self::linesOf('Avenida Ramón Picarte', $answers, static fn (array $said): bool => $said['city'] === 'Valdivia');
		self::assertCount(113, $lines);
		self::assertEqualsCanonicalizing($lines, $row['line']);
		self::assertSame(['Avenida Ramón Picarte', 'Valdivia', true], [$row['name'], $row['city'], $row['street']]);
		self::assertEqualsWithDelta([[-39.8448407, -73.2455486], [-39.8141735, -73.2016348]], $row['bounds'], 1e-9);
		self::assertEqualsWithDelta([
			[-73.412, -40.032, -72.92, -39.636],
			[-73.412, -40.032, -73.166, -39.834],
			[-73.166, -40.032, -72.92, -39.834],
			[-73.412, -39.834, -73.166, -39.636],
			[-73.166, -39.834, -72.92, -39.636],
			[-73.412, -39.834, -73.289, -39.735],
			[-73.289, -39.834, -73.166, -39.735],
			[-73.412, -39.735, -73.289, -39.636],
			[-73.289, -39.735, -73.166, -39.636],
			[-73.289, -39.834, -73.2275, -39.7845],
			[-73.2275, -39.834, -73.166, -39.7845],
			[-73.289, -39.7845, -73.2275, -39.735],
			[-73.2275, -39.7845, -73.166, -39.735],
		], $this->askedBoxes(), 1e-9);
	}

	/** Its answer holds the streets of that name in San Miguel and Estación Central too, and the stops named after it. */
	public function testAStreetOfTheSameNameInAnotherCityIsNotJoined(): void {
		Server::get(ComunaConfig::class)->set(Comuna::of('13101', 'Santiago'));
		$answers = self::wholeStreet('Arturo Prat');

		$row = $this->choose('Arturo Prat', 'Santiago', [[-33.4501, -70.6499], [-33.4481, -70.6496]], ...$answers)->getData()['row'];

		$lines = self::linesOf('Arturo Prat', $answers, static fn (array $said): bool => !isset($said['district']));
		self::assertCount(12, $lines);
		self::assertEqualsCanonicalizing($lines, $row['line']);
		self::assertSame(['http://places.invalid:2322/api'], array_column($this->asked, 0));
		self::assertSame(
			'q=Arturo Prat&countrycode=CL&lang=es&geometry=true&limit=50&bbox=-70.693,-33.479,-70.625,-33.426&dedupe=0&osm_tag=highway',
			urldecode($this->asked[0][1]['query']),
		);
		self::assertTrue($this->asked[0][1]['nextcloud']['allow_local_address']);
	}

	/** @return array<string, array{?string, array<mixed>, list<float>}> the Comuna, the box of the row's line and the one asked: west, south, east, north */
	public static function streetsBoxes(): array {
		return [
			'in the area on screen, with no Comuna' => [null, [[-33.54, -70.6], [-33.52, -70.58]], [-70.61, -33.55, -70.56, -33.5]],
			'outside the Comuna' => ['14101', [[-40.58, -73.14], [-40.57, -73.12]], [-73.24, -40.68, -73.02, -40.47]],
			'across the edge of the Comuna' => ['14101', [[-39.65, -73.2], [-39.6, -73.1]], [-73.3, -39.75, -73.0, -39.5]],
		];
	}

	/** @dataProvider streetsBoxes */
	public function testAStreetIsAskedForInTheAreaOfTheListOrAroundItsOwnLine(?string $cut, array $line, array $box): void {
		if ($cut !== null) {
			Server::get(ComunaConfig::class)->set(Comuna::of($cut, 'Valdivia'));
		}

		$answer = $this->choose('Los Aromos', 'Osorno', $line, self::answer([]));

		self::assertSame([Http::STATUS_OK, ['row' => null]], [$answer->getStatus(), $answer->getData()]);
		self::assertEqualsWithDelta([$box], $this->askedBoxes(), 1e-9);
	}

	/** @return array<string, array{int, int, int}> the request that fails, and the status and the pieces given */
	public static function failedPieces(): array {
		return [
			'the first' => [0, Http::STATUS_SERVICE_UNAVAILABLE, 0],
			// The Comuna's fifty, and those of its south-west quarter the first answer had no room for.
			'the third' => [2, Http::STATUS_OK, 75],
		];
	}

	/** @dataProvider failedPieces */
	public function testARequestThatFailsKeepsThePiecesThatCame(int $failed, int $status, int $pieces): void {
		Server::get(ComunaConfig::class)->set(Comuna::of('14101', 'Valdivia'));
		$answers = self::wholeStreet('Avenida Ramón Picarte');
		$answers[$failed] = 'no JSON';

		[$answer, $logged] = $this->logging(fn (): JSONResponse => $this->choose('Avenida Ramón Picarte', 'Valdivia', self::PICARTE, ...$answers));

		self::assertSame($status, $answer->getStatus());
		self::assertCount($pieces, $answer->getData()['row']['line'] ?? []);
		self::assertCount($failed + 1, $this->asked);
		self::assertSame(1, substr_count($logged, 'A Place search failed'));
		self::assertStringNotContainsString('Picarte', $logged);
	}

	/** Answers that are always full never end by themselves: the six seconds of a text do, and the pieces that came are given. */
	public function testTheRequestsOfAStreetShareSixSeconds(): void {
		$this->placesAt($this->standIn('slow'));

		$start = hrtime(true);
		$answer = $this->ask('Arturo Prat', Server::get(IClientService::class), body: ['bounds' => self::PICARTE, 'city' => 'Santiago'], choosing: true);
		$seconds = (hrtime(true) - $start) / 1e9;

		self::assertSame(Http::STATUS_OK, $answer->getStatus());
		self::assertCount(50, $answer->getData()['row']['line']);
		self::assertGreaterThan(5.5, $seconds);
		self::assertLessThan(8, $seconds);
	}

	/** @return array<string, array{string}> */
	public static function otherAddresses(): array {
		return [
			'a file' => ['file:///etc/passwd'],
			'FTP' => ['ftp://localhost'],
			'no scheme' => ['localhost'],
			'no host' => ['https://'],
			'a space' => ['https://nominatim .invalid'],
			'a user' => ['https://ana@nominatim.invalid'],
			'a user with no name' => ['https://@nominatim.invalid'],
			'a password' => ['https://:clave@nominatim.invalid'],
			'a query' => ['https://nominatim.invalid/?key=1'],
			'a query with nothing in it' => ['https://nominatim.invalid?'],
			'a fragment' => ['https://nominatim.invalid/#search'],
		];
	}

	/** @dataProvider otherAddresses */
	public function testOnlyAnHttpAddressIsAsked(string $address): void {
		Server::get(IAppConfig::class)->setValueString('territorio', OsmSearchService::KEY_URL, $address);

		self::assertSame(Http::STATUS_INTERNAL_SERVER_ERROR, $this->search('farmacia', self::answer())->getStatus());
		self::assertSame([], $this->asked);
	}

	/** @dataProvider otherAddresses */
	public function testAnotherAddressIsNotSavedAndTheOldOneStays(string $address): void {
		$answer = $this->settings()->saveOsmSearch($address);

		self::assertSame(Http::STATUS_UNPROCESSABLE_ENTITY, $answer->getStatus());
		self::assertSame(
			['message' => 'La dirección debe empezar con http:// o https://, sin usuario, contraseña, «?» ni «#».'],
			$answer->getData(),
		);
		$this->search('farmacia', self::answer(self::places(10)));
		self::assertSame(['https://nominatim.invalid/search'], array_column($this->asked, 0));
	}

	/** A body with no address in it would otherwise read as the empty one, and switch the search off. */
	public function testAnAddressThatIsNoTextIsNotSaved(): void {
		foreach ([null, ['https://nominatim.invalid'], 1] as $address) {
			self::assertSame(Http::STATUS_UNPROCESSABLE_ENTITY, $this->settings()->saveOsmSearch($address)->getStatus());
		}
		self::assertSame('https://nominatim.invalid', Server::get(OsmSearchAddress::class)->get());
	}

	public function testTheNextSearchAsksTheAddressAnAdministratorSaved(): void {
		$answer = $this->settings()->saveOsmSearch(' http://10.0.0.7:8080/nominatim/ ');

		self::assertSame(Http::STATUS_OK, $answer->getStatus());
		self::assertSame(['address' => 'http://10.0.0.7:8080/nominatim'], $answer->getData());
		$this->search('farmacia', self::answer(self::places(10)));
		self::assertSame(['http://10.0.0.7:8080/nominatim/search'], array_column($this->asked, 0));
	}

	/** Only a setting nobody has touched gives the public service. */
	public function testWithNothingSetThePublicServiceIsAsked(): void {
		Server::get(IAppConfig::class)->deleteKey('territorio', OsmSearchService::KEY_URL);

		$this->search('farmacia', self::answer(self::places(10)));

		self::assertSame(['https://nominatim.openstreetmap.org/search'], array_column($this->asked, 0));
	}

	public function testWithAnEmptyAddressTheSearchIsRefusedAndNobodyIsAsked(): void {
		self::assertSame(['address' => ''], $this->settings()->saveOsmSearch('  ')->getData());

		$answer = $this->search('farmacia', self::answer());

		self::assertSame(Http::STATUS_UNPROCESSABLE_ENTITY, $answer->getStatus());
		self::assertSame(['message' => 'La búsqueda en OpenStreetMap está apagada.'], $answer->getData());
		self::assertSame([], $this->asked);
	}

	/** Over HTTP, since who may call a route is the platform's to decide. */
	public function testOnlyAnAdministratorReadsOrSavesTheAddress(): void {
		// The web server keeps the settings it read for three seconds, so those of the tests before: a delete makes it forget them.
		$this->request('DELETE', '/ocs/v2.php/apps/provisioning_api/api/v1/config/apps/territorio/' . self::KEY_PLACES_URL);

		$password = bin2hex(random_bytes(16));
		Server::get(IUserManager::class)->createUser(self::STAFF, $password);
		$staff = ['auth' => [self::STAFF, $password], 'http_errors' => false];
		$route = '/index.php/apps/territorio/settings/osm-search';

		$saved = $this->request('PUT', $route, $staff + ['json' => ['address' => '']]);
		self::assertSame(Http::STATUS_FORBIDDEN, $saved->getStatusCode());
		$page = $this->request('GET', '/index.php/settings/admin/territorio', $staff);
		self::assertStringNotContainsString('initial-state-territorio-osmSearchAddress', (string)$page->getBody());

		// The map tells everyone whether the search is on, and nobody where it asks.
		$map = (string)$this->request('GET', '/index.php/apps/territorio/', $staff)->getBody();
		self::assertTrue(self::initialState($map, 'osmSearch'), "a colleague's save switched the search off");
		self::assertStringNotContainsString('osmSearchAddress', $map);
		self::assertFalse(self::initialState($map, 'placeSearch'), 'typing would ask a Place search the instance does not have');

		$settings = (string)$this->request('GET', '/index.php/settings/admin/territorio')->getBody();
		self::assertSame('https://nominatim.invalid', self::initialState($settings, 'osmSearchAddress'));
		try {
			self::assertSame(Http::STATUS_OK, $this->request('PUT', $route, ['json' => ['address' => '']])->getStatusCode());
			$map = (string)$this->request('GET', '/index.php/apps/territorio/', $staff)->getBody();
			self::assertFalse(self::initialState($map, 'osmSearch'));
		} finally {
			$this->request('PUT', $route, ['json' => ['address' => 'https://nominatim.invalid']]);
		}
	}

	/** @return array<string, array{array<string, mixed>, int}> what both searches take */
	public static function questions(): array {
		return [
			'the longest text' => [['text' => str_repeat('ñ', 200)], Http::STATUS_OK],
			'one character more' => [['text' => str_repeat('ñ', 201)], Http::STATUS_UNPROCESSABLE_ENTITY],
			'only spaces' => [['text' => '  '], Http::STATUS_UNPROCESSABLE_ENTITY],
			'a list for a text' => [['text' => ['farmacia']], Http::STATUS_UNPROCESSABLE_ENTITY],
			'the whole world' => [['south' => -90, 'west' => -180, 'north' => 90, 'east' => 180], Http::STATUS_OK],
			'past the south pole' => [['south' => -90.1], Http::STATUS_UNPROCESSABLE_ENTITY],
			'past the north pole' => [['north' => 90.1], Http::STATUS_UNPROCESSABLE_ENTITY],
			'west of the world' => [['west' => -180.1], Http::STATUS_UNPROCESSABLE_ENTITY],
			'east of the world' => [['east' => 180.1], Http::STATUS_UNPROCESSABLE_ENTITY],
			'a text for a number' => [['south' => '-33.55&email=x'], Http::STATUS_UNPROCESSABLE_ENTITY],
			'no number' => [['east' => null], Http::STATUS_UNPROCESSABLE_ENTITY],
			'not a number' => [['north' => NAN], Http::STATUS_UNPROCESSABLE_ENTITY],
		];
	}

	/** @dataProvider questions */
	public function testOnlyWhatTheRouteTakesIsAsked(array $body, int $status): void {
		$answer = $this->ask('farmacia', $this->clients(self::answer()), body: $body);

		self::assertSame($status, $answer->getStatus());
		self::assertCount($status === Http::STATUS_OK ? 2 : 0, $this->asked);
	}

	/** @dataProvider questions */
	public function testOnlyWhatTheRouteTakesIsAskedWhileTyping(array $body, int $status): void {
		$this->placesAt(self::PLACES);

		self::assertSame($status, $this->ask('farm', $this->clients(self::answer()), body: $body, typing: true)->getStatus());
		self::assertCount($status === Http::STATUS_OK ? 4 : 0, $this->asked);
	}

	/** @return array<string, array{array<string, mixed>, int}> the same, and the box of the row's line */
	public static function choices(): array {
		return self::questions() + [
			'a city that is no text' => [['city' => ['Valdivia']], Http::STATUS_OK],
			'no bounds' => [['bounds' => null], Http::STATUS_UNPROCESSABLE_ENTITY],
			'bounds that are a text' => [['bounds' => 'box'], Http::STATUS_UNPROCESSABLE_ENTITY],
			'bounds with one corner' => [['bounds' => [[-39.84, -73.24]]], Http::STATUS_UNPROCESSABLE_ENTITY],
			'bounds past the south pole' => [['bounds' => [[-90.1, -73.24], [-39.82, -73.2]]], Http::STATUS_UNPROCESSABLE_ENTITY],
		];
	}

	/** @dataProvider choices */
	public function testOnlyWhatTheRouteTakesIsAskedForAStreet(array $body, int $status): void {
		$this->placesAt(self::PLACES);

		$answer = $this->ask('Picarte', $this->clients(self::answer([])), body: $body + ['city' => 'Valdivia', 'bounds' => self::PICARTE], choosing: true);

		self::assertSame($status, $answer->getStatus());
		self::assertCount($status === Http::STATUS_OK ? 1 : 0, $this->asked);
	}

	public function testAnySignedInPersonAsksThroughTheRoutesAndNobodyElse(): void {
		$password = bin2hex(random_bytes(16));
		Server::get(IUserManager::class)->createUser(self::STAFF, $password);
		$body = ['json' => ['text' => 'farmacia', 'bounds' => self::PICARTE] + self::ON_SCREEN, 'http_errors' => false];

		// This process's app configuration is not the web server's: the instance's own address stands.
		$staff = $this->request('POST', '/index.php/apps/territorio/osm-search', $body + ['auth' => [self::STAFF, $password]]);
		self::assertSame(Http::STATUS_INTERNAL_SERVER_ERROR, $staff->getStatusCode());
		self::assertSame(['message' => 'OpenStreetMap no respondió.'], json_decode((string)$staff->getBody(), true));

		foreach (['place-search', 'place-search/street'] as $route) {
			$staff = $this->request('POST', "/index.php/apps/territorio/$route", $body + ['auth' => [self::STAFF, $password]]);
			self::assertSame(Http::STATUS_SERVICE_UNAVAILABLE, $staff->getStatusCode(), $route);
		}

		foreach (['osm-search', 'place-search', 'place-search/street'] as $route) {
			$nobody = $this->request('POST', "/index.php/apps/territorio/$route", $body + ['auth' => null]);
			self::assertSame(Http::STATUS_UNAUTHORIZED, $nobody->getStatusCode(), $route);
		}
	}

	/**
	 * @param callable(): JSONResponse $ask
	 * @return array{JSONResponse, string} its answer, and what was logged meanwhile, with the log at its most talkative
	 */
	private function logging(callable $ask): array {
		$this->setSystemValue('loglevel', 0);
		$log = Server::get(IConfig::class)->getSystemValueString('logfile')
			?: Server::get(IConfig::class)->getSystemValueString('datadirectory') . '/nextcloud.log';
		clearstatcache();
		$before = is_file($log) ? (int)filesize($log) : 0;

		return [$ask(), (string)file_get_contents($log, offset: $before)];
	}

	/** The one plain answer of every failure and its one line in the log, however many requests failed. */
	private function assertFailsQuietly(bool $typing = false): void {
		[$answer, $logged] = $this->logging(fn (): JSONResponse => $this->ask(self::TYPED, Server::get(IClientService::class), typing: $typing));

		self::assertSame($typing ? Http::STATUS_SERVICE_UNAVAILABLE : Http::STATUS_INTERNAL_SERVER_ERROR, $answer->getStatus());
		self::assertSame(['message' => $typing ? 'unavailable' : 'OpenStreetMap no respondió.'], $answer->getData());
		self::assertSame(1, substr_count($logged, $typing ? 'A Place search failed' : 'An OpenStreetMap search failed'));
		foreach (['Rosa', 'Secreta', '4711', 'Service text'] as $secret) {
			self::assertStringNotContainsString($secret, $logged);
		}
	}

	/**
	 * With no memory cache and no wait for a turn, unless the test is about them.
	 *
	 * @param array<string, mixed> $body what the browser sends in place of its usual area
	 */
	private function ask(
		string $text,
		IClientService $clients,
		?TaxonomyService $taxonomy = null,
		array $body = [],
		?ICacheFactory $caches = null,
		?OsmSearchPace $pace = null,
		bool $typing = false,
		bool $choosing = false,
	): JSONResponse {
		$controller = new OsmSearchController(Server::get(IRequest::class), new OsmSearchService(
			$clients,
			Server::get(OsmSearchAddress::class),
			Server::get(ComunaConfig::class),
			$taxonomy ?? Server::get(TaxonomyService::class),
			Server::get(IAppManager::class),
			Server::get(LoggerInterface::class),
			Server::get(FeatureMapper::class),
			$caches ?? $this->caches(new NullCache()),
			$pace ?? $this->createStub(OsmSearchPace::class),
		), Server::get(OsmSearchAddress::class));

		$body += ['text' => $text] + self::ON_SCREEN;

		return match (true) {
			$typing => $controller->places(...$body),
			$choosing => $controller->street(...$body),
			default => $controller->search(...$body),
		};
	}

	private function search(string $text, string $answer, ?TaxonomyService $taxonomy = null): JSONResponse {
		return $this->ask($text, $this->clients($answer), $taxonomy);
	}

	/** What typing $text comes to, with a Place search that gives these answers in turn. */
	private function type(string $text, string ...$answers): JSONResponse {
		$this->placesAt(self::PLACES);

		return $this->ask($text, $this->clients(...$answers), typing: true);
	}

	/** What choosing a street found while typing comes to: its row's name, city and bounds, and the answers in turn. */
	private function choose(string $name, string $city, array $bounds, string ...$answers): JSONResponse {
		$this->placesAt(self::PLACES);

		return $this->ask($name, $this->clients(...$answers), body: ['city' => $city, 'bounds' => $bounds], choosing: true);
	}

	/** @return list<string> what Photon gave for the pieces of the street $name, in the order they are asked */
	private static function wholeStreet(string $name): array {
		$answers = json_decode((string)file_get_contents(__DIR__ . '/../fixtures/photon-whole-streets.json'), true)[$name];

		return array_map(static fn (array $answer): string => json_encode($answer, JSON_THROW_ON_ERROR), array_values($answers));
	}

	/**
	 * @param list<string> $answers
	 * @param callable(array<string, mixed>): bool $ofCity
	 * @return list<list<array{float, float}>> the line of each street $name they hold, once and with its latitude first
	 */
	private static function linesOf(string $name, array $answers, callable $ofCity): array {
		$lines = [];
		foreach ($answers as $answer) {
			foreach (json_decode($answer, true)['features'] as ['properties' => $said, 'geometry' => $geometry]) {
				if ($said['type'] === 'street' && $said['name'] === $name && $ofCity($said)) {
					$lines[$said['osm_id']] = array_map(array_reverse(...), $geometry['coordinates']);
				}
			}
		}

		return array_values($lines);
	}

	/** @return list<list<float>> the box of each request: west, south, east, north */
	private function askedBoxes(): array {
		return array_map(static function (array $asked): array {
			parse_str($asked[1]['query'], $query);

			return array_map(floatval(...), explode(',', $query['bbox']));
		}, $this->asked);
	}

	/** @return list<string> what Photon gave for $text in the Comuna extent, a degree around it and the whole country, and the Comuna's stops, car parks and paths */
	private static function photon(string $text, string $saved = 'photon-valdivia.json'): array {
		$answers = json_decode((string)file_get_contents(__DIR__ . "/../fixtures/$saved"), true)[$text];

		return array_map(static fn (string $asked): string => json_encode($answers[$asked], JSON_THROW_ON_ERROR), ['comuna', 'wider', 'chile', 'last']);
	}

	/** @return list<array{string, string}> */
	private static function namesAndCities(array $rows): array {
		return array_map(static fn (array $row): array => [$row['name'], $row['city']], $rows);
	}

	private function settings(): AdminSettingsController {
		return new AdminSettingsController(
			Server::get(IRequest::class),
			Server::get(ComunaConfig::class),
			Server::get(OsmSearchAddress::class),
		);
	}

	/** What a page of this app says to its script under $key. */
	private static function initialState(string $page, string $key): mixed {
		self::assertSame(1, preg_match("/id=\"initial-state-territorio-$key\" value=\"([^\"]*)\"/", $page, $found), "the page says no $key");

		return json_decode((string)base64_decode($found[1], true), true);
	}

	/** An HTTP client that writes down what it is asked and replies with each answer in turn, the last from then on. */
	private function clients(string ...$answers): IClientService {
		$client = $this->createStub(IClient::class);
		$client->method('get')->willReturnCallback(function (string $url, array $options) use (&$answers): IResponse {
			$this->asked[] = [$url, $options];
			$response = $this->createStub(IResponse::class);
			$response->method('getStatusCode')->willReturn(Http::STATUS_OK);
			$response->method('getBody')->willReturn(count($answers) > 1 ? array_shift($answers) : $answers[0]);

			return $response;
		});
		$clients = $this->createStub(IClientService::class);
		$clients->method('newClient')->willReturnCallback(function () use ($client): IClient {
			$this->started[] = hrtime(true);

			return $client;
		});

		return $clients;
	}

	private function caches(ICache $cache): ICacheFactory {
		$caches = $this->createStub(ICacheFactory::class);
		$caches->method('createDistributed')->willReturn($cache);

		return $caches;
	}

	private function paceIn(string $folder): OsmSearchPace {
		$temp = $this->createStub(ITempManager::class);
		$temp->method('getTempBaseDir')->willReturn($folder);

		return new OsmSearchPace($temp, Server::get(IConfig::class));
	}

	/**
	 * Starts the same search in $count processes at the same moment, none of them with a memory cache.
	 *
	 * @return list<array{process: resource, output: resource}>
	 */
	private function atOnce(int $count): array {
		$searches = [];
		$inputs = [];
		for ($i = 0; $i < $count; $i++) {
			$process = proc_open(
				[PHP_BINARY, '-d', 'apc.enable_cli=0', __DIR__ . '/../fixtures/osm-search.php'],
				[['pipe', 'r'], ['pipe', 'w']],
				$pipes,
			);
			$searches[] = ['process' => $process, 'output' => $pipes[1]];
			$inputs[] = $pipes[0];
		}
		foreach ($searches as $search) {
			self::assertSame("ready\n", fgets($search['output']));
		}
		foreach ($inputs as $input) {
			fwrite($input, "go\n");
		}

		return $searches;
	}

	/**
	 * @param list<array{process: resource, output: resource}> $searches
	 * @return list<array{memoryCache: bool, started: ?int, seconds: float, status: int, message: ?string}>
	 */
	private function results(array $searches): array {
		return array_map(static function (array $search): array {
			$result = json_decode((string)fgets($search['output']), true, flags: JSON_THROW_ON_ERROR);
			proc_close($search['process']);

			return $result;
		}, $searches);
	}

	/** @param list<int> $starts in nanoseconds, in any order */
	private static function assertASecondApart(array $starts): void {
		sort($starts);
		for ($i = 1; $i < count($starts); $i++) {
			self::assertGreaterThanOrEqual(1_000_000_000, $starts[$i] - $starts[$i - 1]);
		}
	}

	/** The saved answer, or one with these results in it. */
	private static function answer(?array $features = null): string {
		$saved = (string)file_get_contents(__DIR__ . '/../fixtures/osm-valdivia.json');

		return $features === null
			? $saved
			: json_encode(['features' => $features] + json_decode($saved, true), JSON_THROW_ON_ERROR);
	}

	/** @return list<array<string, mixed>> the results saved of a search for «Picarte» */
	private static function picarte(): array {
		return json_decode((string)file_get_contents(__DIR__ . '/../fixtures/osm-picarte.json'), true)['features'];
	}

	/** The saved answer's first result, a pharmacy, saying $said instead. */
	private static function saying(array $said = []): array {
		return array_replace_recursive(
			json_decode(self::answer(), true)['features'][0],
			['properties' => ['geocoding' => $said]],
		);
	}

	/** @return list<array<string, mixed>> $count pharmacies, «Farmacia 1» and on. Ten are rows enough for one request. */
	private static function places(int $count): array {
		return array_map(static fn (int $n): array => self::saying(['osm_id' => $n, 'name' => "Farmacia $n"]), range(1, $count));
	}

	/** What places a record $metres north of the saved answer's first result, at 111,320 m a degree. */
	private static function north(float $metres): array {
		return ['geometry' => ['type' => 'Point', 'coordinates' => [-73.2469367, -39.8128443 + $metres / 111_320]]];
	}

	private function unclassifiedId(): int {
		foreach (Server::get(TaxonomyService::class)->subcategoryIndex() as $id => $pair) {
			if ($pair['category'] === 'sin_clasificar' && $pair['subcategory'] === 'otro') {
				return $id;
			}
		}

		self::fail('the seed should have created «Sin clasificar · Otro»');
	}

	/** Runs the stand-in service and points the search a person runs at the way it is to answer. */
	private function startStandIn(string $how): void {
		$this->pointAt($this->standIn($how));
	}

	/** Runs the stand-in service and gives the address where it answers that way. */
	private function standIn(string $how): string {
		if ($this->standIn === null) {
			$free = stream_socket_server('tcp://127.0.0.1:0');
			$this->standInAddress = (string)stream_socket_get_name($free, false);
			fclose($free);
			$this->receivedFile = (string)tempnam(sys_get_temp_dir(), 'osm');
			$this->standIn = proc_open(
				[PHP_BINARY, '-S', $this->standInAddress, __DIR__ . '/../fixtures/osm-service.php'],
				[1 => ['file', '/dev/null', 'w'], 2 => ['pipe', 'w']],
				$pipes,
				env_vars: ['RECEIVED' => $this->receivedFile],
			);
			self::assertStringContainsString('started', (string)fgets($pipes[2]));
		}

		return "http://$this->standInAddress/$how";
	}

	private function pointAt(string $address): void {
		// The suite's own setting, which also lets Nextcloud's client reach this machine.
		$this->setSystemValue('allow_local_remote_servers', true);
		Server::get(IAppConfig::class)->setValueString('territorio', OsmSearchService::KEY_URL, $address);
	}

	private function placesAt(string $address): void {
		Server::get(IAppConfig::class)->setValueString('territorio', self::KEY_PLACES_URL, $address);
	}

	private function setSystemValue(string $key, mixed $value): void {
		$this->system += [$key => Server::get(IConfig::class)->getSystemValue($key, null)];
		Server::get(IConfig::class)->setSystemValue($key, $value);
	}

	/** @return list<array{uri: string, headers: array<string, string>}> */
	private function received(): array {
		return array_map(static fn (string $line): array => json_decode($line, true), file($this->receivedFile));
	}
}
