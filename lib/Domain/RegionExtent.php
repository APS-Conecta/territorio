<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Domain;

/**
 * The Region extent of a Comuna (CONTEXT.md): the Comuna extents of its region, and the box around them.
 *
 * The box alone says too much: Isla de Pascua stretches Valparaíso's over half of Chile.
 *
 * Depends on no OCP class, so it tests in bare PHP.
 */
final class RegionExtent {
	/** @param non-empty-list<BoundingBox> $comunas */
	private function __construct(
		private readonly array $comunas,
	) {
	}

	/** The first two digits of a CUT are the region's. Null when no Comuna extent shares them, as with no Comuna chosen. */
	public static function forCut(string $cut): ?self {
		$comunas = [];
		foreach (ComunaExtentTable::BY_CUT as $other => $row) {
			if (substr((string)$other, 0, 2) === substr($cut, 0, 2)) {
				$comunas[] = ComunaExtent::of(...$row)->box();
			}
		}

		return $comunas === [] ? null : new self($comunas);
	}

	public function box(): BoundingBox {
		return BoundingBox::around(array_merge(...array_map(
			static fn (BoundingBox $comuna): array => [
				[$comuna->minLon(), $comuna->minLat()],
				[$comuna->maxLon(), $comuna->maxLat()],
			],
			$this->comunas,
		)));
	}

	/** Whether a coordinate falls in one of the Comuna extents, not only in the box around them. */
	public function holds(float $lon, float $lat): bool {
		foreach ($this->comunas as $comuna) {
			if ($comuna->holds($lon, $lat)) {
				return true;
			}
		}

		return false;
	}
}
