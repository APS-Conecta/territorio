<?php

declare(strict_types=1);

namespace OCA\Territorio\Migration;

use Closure;
use OCP\DB\ISchemaWrapper;
use OCP\DB\Types;
use OCP\Migration\IOutput;
use OCP\Migration\SimpleMigrationStep;

class Version001300Date20260808140000 extends SimpleMigrationStep {
	public function changeSchema(IOutput $output, Closure $schemaClosure, array $options): ?ISchemaWrapper {
		/** @var ISchemaWrapper $schema */
		$schema = $schemaClosure();

		$features = $schema->getTable('territorio_feature');
		if (!$features->hasColumn('merged_into')) {
			$features->addColumn('merged_into', Types::BIGINT, ['notnull' => false]);
		}

		if (!$schema->hasTable('territorio_duplicate')) {
			$table = $schema->createTable('territorio_duplicate');
			$table->addColumn('id', Types::BIGINT, [
				'autoincrement' => true,
				'notnull' => true,
			]);
			$table->addColumn('first_id', Types::BIGINT, ['notnull' => true]);
			$table->addColumn('second_id', Types::BIGINT, ['notnull' => true]);
			$table->addColumn('reason', Types::STRING, ['notnull' => true, 'length' => 32]);
			$table->addColumn('status', Types::STRING, [
				'notnull' => true,
				'length' => 16,
				'default' => 'pending',
			]);
			$table->addColumn('found_at', Types::DATETIME, ['notnull' => true]);
			$table->addColumn('resolved_by', Types::STRING, ['notnull' => false, 'length' => 64]);

			$table->setPrimaryKey(['id']);
			$table->addUniqueIndex(['first_id', 'second_id'], 'terr_dup_pair_idx');
			$table->addIndex(['status'], 'terr_dup_status_idx');
		}

		return $schema;
	}
}
