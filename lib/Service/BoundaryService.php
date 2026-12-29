<?php

declare(strict_types=1);

namespace OCA\Territorio\Service;

use OCA\Territorio\Db\Feature;
use OCA\Territorio\Db\FeatureMapper;

/** The Boundary features in a box, for a drawing to snap to. */
class BoundaryService {
	public function __construct(
		private FeatureMapper $features,
	) {
	}

	/**
	 * The live lines in the box; a retired one is left out (ADR-0005).
	 *
	 * @return array{features: list<array<string, mixed>>}
	 */
	public function inView(float $south, float $west, float $north, float $east): array {
		return [
			'features' => array_map(
				// Deliberately not toClient(): a boundary feature has no colour, no
				// contact and no assignment, and shipping eleven thousand of those keys
				// would be most of the payload.
				static fn (Feature $feature): array => [
					'id' => (int)$feature->getId(),
					'name' => $feature->getName(),
					'geometry' => json_decode((string)$feature->getGeometry(), true),
				],
				$this->features->findBoundariesIn($south, $west, $north, $east),
			),
		];
	}
}
