<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Domain;

use APS\Common\Text;

/**
 * An OpenStreetMap result (CONTEXT.md), read out of one feature of Nominatim's geocodejson answer or
 * of Photon's, which says the same with no `geocoding` around it and a letter for the type:
 * https://nominatim.org/release-docs/latest/api/Output/#geocodejson
 * https://github.com/komoot/photon/blob/master/docs/api-v1.md
 *
 * Depends on no OCP class, so it tests in bare PHP.
 */
final class OsmResult {
	/** Where each main OpenStreetMap tag is filed, as `category/subcategory`; any other tag is unclassified. */
	private const SUBCATEGORIES = [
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
	];

	private const ID_LETTERS = ['node' => 'N', 'way' => 'W', 'relation' => 'R', 'N' => 'N', 'W' => 'W', 'R' => 'R'];

	private function __construct(
		/** Its OpenStreetMap id, as the service takes it back: N, W or R and digits. */
		public readonly string $id,
		public readonly bool $street,
		/** A place's `category/subcategory`; null for a tag the table does not have. */
		public readonly ?string $subcategory,
		public readonly string $name,
		private readonly string $address,
		private readonly string $district,
		private readonly string $city,
		private readonly string $county,
		public readonly BoundingBox $box,
		/** @var list<list<array{float, float}>> a street's, in one or more parts, each position as [longitude, latitude] */
		private readonly array $lines,
	) {
	}

	/** Null for a result with no OpenStreetMap object behind it, such as a postcode, or with no position. */
	public static function read(mixed $feature): ?self {
		$said = (array)($feature['properties']['geocoding'] ?? $feature['properties'] ?? null);
		$letter = self::ID_LETTERS[self::text($said, 'osm_type')] ?? null;
		$lines = self::lines([$feature['geometry']['coordinates'] ?? null]);
		if ($letter === null || !is_int($said['osm_id'] ?? null) || $lines === []) {
			return null;
		}

		return new self(
			$letter . $said['osm_id'],
			($said['type'] ?? null) === 'street',
			self::SUBCATEGORIES[self::text($said, 'osm_key') . '=' . self::text($said, 'osm_value')] ?? null,
			self::text($said, 'name'),
			trim(self::text($said, 'street') . ' ' . self::text($said, 'housenumber')),
			self::text($said, 'district'),
			self::text($said, 'city'),
			self::text($said, 'county'),
			BoundingBox::around(array_merge(...$lines)),
			$lines,
		);
	}

	/**
	 * One result per street, whose pieces OpenStreetMap keeps apart: those of one name in the city their row says,
	 * ignoring case and accents.
	 *
	 * @param array<self> $results
	 * @return list<self> each street in its first piece's place, with one box and one line
	 */
	public static function joinStreets(array $results): array {
		$joined = [];
		foreach ($results as $result) {
			if (!$result->street) {
				$joined[] = $result;
				continue;
			}
			$key = self::streetKey($result->name, $result->shownCity());
			$first = $joined[$key] ?? null;
			$joined[$key] = $first === null ? $result : $first->extendedBy($result);
		}

		return array_values($joined);
	}

	/** What makes two pieces one street. */
	private static function streetKey(string $name, string $city): string {
		return 'street ' . Text::fold($name) . "\n" . Text::fold($city);
	}

	/** Whether it is a piece of the street a row names, as {@see joinStreets()} joins them. */
	public function isPieceOf(string $name, string $city): bool {
		return $this->street && self::streetKey($this->name, $this->shownCity()) === self::streetKey($name, $city);
	}

	private function extendedBy(self $piece): self {
		$lines = [...$this->lines, ...$piece->lines];

		return new self(
			$this->id,
			$this->street,
			$this->subcategory,
			$this->name,
			$this->address,
			$this->district,
			$this->city,
			$this->county,
			BoundingBox::around(array_merge(...$lines)),
			$lines,
		);
	}

	/**
	 * The city its row says. In Santiago, whose city the service gives as «Santiago» or not at all, the comuna: its
	 * district. With neither, the province: its county.
	 */
	private function shownCity(): string {
		return in_array($this->city, ['', 'Santiago'], true) && $this->district !== '' ? $this->district : ($this->city ?: $this->county);
	}

	/** Whether each word of $typed begins a word of its name, street, number, comuna or city, ignoring case and accents. */
	public function fits(string $typed): bool {
		$own = ' ' . implode(' ', self::words("$this->name $this->address $this->district $this->city"));
		foreach (self::words($typed) as $word) {
			if (!str_contains($own, ' ' . $word)) {
				return false;
			}
		}

		return true;
	}

	/** @return list<string> */
	private static function words(string $text): array {
		return preg_split('/[^\p{L}\p{N}]+/u', Text::fold($text), flags: PREG_SPLIT_NO_EMPTY);
	}

	/** The point itself, or the middle of an outline. */
	private function lat(): float {
		return ($this->box->minLat() + $this->box->maxLat()) / 2;
	}

	/** See {@see lat()}. */
	private function lon(): float {
		return ($this->box->minLon() + $this->box->maxLon()) / 2;
	}

	/**
	 * What the browser receives of it, and nothing else of the service's answer.
	 *
	 * @param ?int $subcategoryId null for a street, which is filed under none
	 * @return array{street: bool, name: string, address: string, city: string, subcategoryId: ?int, lat: float, lon: float, bounds: array{array{float, float}, array{float, float}}, line: list<list<array{float, float}>>}
	 */
	public function toClient(?int $subcategoryId): array {
		return [
			'street' => $this->street,
			'name' => $this->name,
			'address' => $this->address,
			'city' => $this->shownCity(),
			'subcategoryId' => $subcategoryId,
			'lat' => $this->lat(),
			'lon' => $this->lon(),
			'bounds' => $this->box->corners(),
			// Latitude first, as Leaflet draws it. A place is shown by its point alone.
			'line' => $this->street
				? array_map(static fn (array $line): array => array_map(array_reverse(...), $line), $this->lines)
				: [],
		];
	}

	/** @param array<string, mixed> $said */
	private static function text(array $said, string $key): string {
		return is_string($said[$key] ?? null) ? trim($said[$key]) : '';
	}

	/**
	 * Every line of positions in $node, whatever a geometry's type nests them in; a point is a line of one.
	 *
	 * @return list<non-empty-list<array{float, float}>>
	 */
	private static function lines(mixed $node): array {
		$nested = is_array($node) ? array_values($node) : [];
		$line = array_values(array_filter(array_map(self::position(...), $nested)));

		return $line !== [] ? [$line] : array_merge(...array_map(self::lines(...), $nested));
	}

	/** @return ?array{float, float} null for anything but two numbers */
	private static function position(mixed $node): ?array {
		[$lon, $lat] = (is_array($node) ? $node : []) + [null, null];

		return (is_float($lon) || is_int($lon)) && (is_float($lat) || is_int($lat)) ? [(float)$lon, (float)$lat] : null;
	}
}
