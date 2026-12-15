<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Migration;

use Closure;
use OCP\DB\ISchemaWrapper;
use OCP\Migration\IOutput;
use OCP\Migration\SimpleMigrationStep;

/** Drops what duplicate review stored (#304) and the Dataset's never-read `origin` (#307); a merged record stays Retired, with its history. */
class Version001900Date20261215000000 extends SimpleMigrationStep {
	public function changeSchema(IOutput $output, Closure $schemaClosure, array $options): ?ISchemaWrapper {
		/** @var ISchemaWrapper $schema */
		$schema = $schemaClosure();
		if ($schema->hasTable('territorio_duplicate')) {
			$schema->dropTable('territorio_duplicate');
		}
		foreach (['territorio_feature' => 'merged_into', 'territorio_import' => 'duplicates', 'territorio_dataset' => 'origin'] as $table => $column) {
			if ($schema->getTable($table)->hasColumn($column)) {
				$schema->getTable($table)->dropColumn($column);
			}
		}

		return $schema;
	}
}
