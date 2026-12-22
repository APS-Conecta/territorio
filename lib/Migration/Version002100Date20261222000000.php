<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Migration;

use Closure;
use OCP\DB\ISchemaWrapper;
use OCP\DB\Types;
use OCP\Migration\IOutput;
use OCP\Migration\SimpleMigrationStep;

/** A Sector population: the registered people and the date of that count (#320). */
class Version002100Date20261222000000 extends SimpleMigrationStep {
	public function changeSchema(IOutput $output, Closure $schemaClosure, array $options): ?ISchemaWrapper {
		/** @var ISchemaWrapper $schema */
		$schema = $schemaClosure();
		$table = $schema->getTable('territorio_feature');
		foreach (['population' => Types::INTEGER, 'population_date' => Types::DATE] as $column => $type) {
			if (!$table->hasColumn($column)) {
				$table->addColumn($column, $type, ['notnull' => false]);
			}
		}

		return $schema;
	}
}
