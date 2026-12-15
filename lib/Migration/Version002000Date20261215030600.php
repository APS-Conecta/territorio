<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Migration;

use Closure;
use OCA\Territorio\Domain\LimitParts;
use OCP\DB\QueryBuilder\IQueryBuilder;
use OCP\IDBConnection;
use OCP\Migration\IOutput;
use OCP\Migration\SimpleMigrationStep;

/** A Sector's Limit stored as parts becomes their text, and a Limit that is text already keeps it (#306). */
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
			$write = $this->db->getQueryBuilder();
			$write->update('territorio_feature')
				->set('boundary_limit', $write->createNamedParameter(LimitParts::text((string)$row['boundary_limit'])))
				->where($write->expr()->eq('id', $write->createNamedParameter((int)$row['id'], IQueryBuilder::PARAM_INT)))
				->executeStatement();
		}
		$rows->closeCursor();
	}
}
