<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Domain;

/**
 * An OpenStreetMap result (CONTEXT.md), read out of one feature of Nominatim's geocodejson answer:
 * https://nominatim.org/release-docs/latest/api/Output/#geocodejson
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

	private function __construct(
		public readonly bool $street,
		/** A place's `category/subcategory`; null for a tag the table does not have. */
		public readonly ?string $subcategory,
		private readonly string $name,
		private readonly string $address,
		private readonly BoundingBox $box,
	) {
	}

	/** Null for a result with no OpenStreetMap object behind it, such as a postcode, or with no position. */
	public static function read(mixed $feature): ?self {
		$said = $feature['properties']['geocoding'] ?? null;
		$positions = self::positions($feature['geometry']['coordinates'] ?? null);
		if (!isset($said['osm_type'], $said['osm_id']) || $positions === []) {
			return null;
		}

		return new self(
			($said['type'] ?? null) === 'street',
			self::SUBCATEGORIES[self::text($said, 'osm_key') . '=' . self::text($said, 'osm_value')] ?? null,
			self::text($said, 'name'),
			trim(self::text($said, 'street') . ' ' . self::text($said, 'housenumber')),
			BoundingBox::around($positions),
		);
	}

	/**
	 * What the browser receives of it, and nothing else of the service's answer.
	 *
	 * @param ?int $subcategoryId null for a street, which is filed under none
	 * @return array{street: bool, name: string, address: string, subcategoryId: ?int, lat: float, lon: float, bounds: array{array{float, float}, array{float, float}}}
	 */
	public function toClient(?int $subcategoryId): array {
		return [
			'street' => $this->street,
			'name' => $this->name,
			'address' => $this->address,
			'subcategoryId' => $subcategoryId,
			// The point itself, or the middle of an outline.
			'lat' => ($this->box->minLat() + $this->box->maxLat()) / 2,
			'lon' => ($this->box->minLon() + $this->box->maxLon()) / 2,
			'bounds' => $this->box->corners(),
		];
	}

	/** @param array<string, mixed> $said */
	private static function text(array $said, string $key): string {
		return is_string($said[$key] ?? null) ? trim($said[$key]) : '';
	}

	/**
	 * Every position of a geometry's coordinates, whatever its type nests them in.
	 *
	 * @return list<array{float, float}>
	 */
	private static function positions(mixed $node): array {
		if (!is_array($node)) {
			return [];
		}
		[$lon, $lat] = $node + [null, null];
		if ((is_float($lon) || is_int($lon)) && (is_float($lat) || is_int($lat))) {
			return [[(float)$lon, (float)$lat]];
		}

		return array_merge(...array_map(self::positions(...), array_values($node)));
	}
}
