<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Domain;

/** A Sector's Limit stored as JSON parts that each carry a name, said as text. */
final class LimitParts {
	/** The picked names once each, then the typed stretches; null for no parts. Any other value comes back as it is. */
	public static function text(?string $stored): ?string {
		$parts = json_decode((string)$stored, true);
		if (!is_array($parts) || array_filter($parts, static fn ($part): bool => !is_string($part['name'] ?? null)) !== []) {
			return $stored;
		}
		usort($parts, static fn (array $a, array $b): int => isset($b['featureId']) <=> isset($a['featureId']));
		$text = implode(', ', array_unique(array_column($parts, 'name')));

		return $text === '' ? null : $text;
	}
}
