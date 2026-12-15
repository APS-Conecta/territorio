<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Migration;

use Closure;
use OCP\DB\QueryBuilder\IQueryBuilder;
use OCP\IDBConnection;
use OCP\Migration\IOutput;
use OCP\Migration\SimpleMigrationStep;

/** A Sector's Limit stored as parts becomes text: the picked names once each, then the typed stretches (#306). */
class Version002000Date20261215030600 extends SimpleMigrationStep {
	public function __construct(
		private IDBConnection $db,
	) {
	}

	public function postSchemaChange(IOutput $output, Closure $schemaClosure, array $options): void {
		$read = $this->db->getQueryBuilder();
		$rows = $read->select('id', 'boundary_limit')->from('territorio_feature')
			->where($read->expr()->isNotNull('boundary_limit'))->executeQuery();
		while ($row = $rows->fetch()) {
			$parts = json_decode((string)$row['boundary_limit'], true);
			// Text is left as it is: a Limit typed since, or one this step already wrote.
			if (!is_array($parts) || array_filter($parts, static fn ($part): bool => !is_string($part['name'] ?? null)) !== []) {
				continue;
			}
			usort($parts, static fn (array $a, array $b): int => isset($b['featureId']) <=> isset($a['featureId']));
			$text = implode(', ', array_unique(array_column($parts, 'name')));
			$write = $this->db->getQueryBuilder();
			$write->update('territorio_feature')
				->set('boundary_limit', $write->createNamedParameter($text === '' ? null : $text))
				->where($write->expr()->eq('id', $write->createNamedParameter((int)$row['id'], IQueryBuilder::PARAM_INT)))
				->executeStatement();
		}
		$rows->closeCursor();
	}
}
