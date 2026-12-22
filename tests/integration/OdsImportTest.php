<?php

declare(strict_types=1);

namespace OCA\Territorio\Tests\Integration;

use OCA\Territorio\Db\FeatureMapper;
use OCA\Territorio\Exception\InvalidImportException;
use OCA\Territorio\Service\ExportService;
use OCA\Territorio\Service\FeatureService;
use OCA\Territorio\Service\OdsAssets;
use OCA\Territorio\Service\OdsImportService;
use OCA\Territorio\Service\OdsWorkbook;
use OCA\Territorio\Service\RevertService;
use OCP\Server;

final class OdsImportTest extends IntegrationTestCase {
	public function testPreviewWritesNothingAndSelectedImportCanBeUndone(): void {
		$slug = 'test-ods-' . bin2hex(random_bytes(4));
		$this->datasets[] = $slug;
		$bytes = OdsWorkbook::write(['Activos' => [array_values(OdsAssets::COLUMNS),
			['', '', 'ODS test community place', 'salud', 'otro', '-33.52', '-70.58', 'Una dirección', '', '', '', '', '', 'Nota']]]);
		$service = Server::get(OdsImportService::class);
		$before = Server::get(FeatureService::class)->currentRevision();
		$preview = $service->preview($bytes, $slug);
		self::assertSame($before, Server::get(FeatureService::class)->currentRevision());
		self::assertSame('new', $preview['rows'][0]['status']);
		$batch = $service->commit($bytes, $slug, $preview['revision'], [['row' => 2, 'clear' => []]], 'admin', $preview['taxonomySignature']);
		self::assertSame(1, $batch->getCreated());
		$revert = Server::get(RevertService::class)->revert((int)$batch->getId(), 'admin');
		self::assertSame(1, $revert->getUpdated());
	}

	public function testExportedManualRecordUpdatesItselfAndBlankCellsPreserveInformation(): void {
		$id = $this->place('ODS roundtrip', ['phone' => '+56911111111', 'notes' => 'Keep this note']);
		$bytes = Server::get(ExportService::class)->export([$id], 'ods', true)['body'];
		$table = OdsWorkbook::read($bytes);
		$table[1][2] = 'ODS renamed';
		$table[1][8] = '';
		$table[1][13] = '';
		$edited = OdsWorkbook::write(['Activos' => $table]);
		$slug = 'test-ods-' . bin2hex(random_bytes(4));
		$this->datasets[] = $slug;
		$service = Server::get(OdsImportService::class);
		$preview = $service->preview($edited, $slug);
		self::assertSame('update', $preview['rows'][0]['status']);
		$batch = $service->commit($edited, $slug, $preview['revision'], [['row' => 2, 'clear' => []]], 'admin', $preview['taxonomySignature']);
		self::assertSame(0, $batch->getCreated());
		self::assertSame(1, $batch->getUpdated());
		$feature = Server::get(FeatureMapper::class)->find($id);
		self::assertSame('ODS renamed', $feature->getName());
		self::assertSame('+56911111111', $feature->getPhone());
		self::assertSame('Keep this note', $feature->getNotes());
	}

	public function testChangedRegistryRejectsCommitBeforeWriting(): void {
		$id = $this->place('ODS stale');
		$bytes = Server::get(ExportService::class)->export([$id], 'ods', false)['body'];
		$service = Server::get(OdsImportService::class);
		$preview = $service->preview($bytes, 'test-ods-stale');
		$this->place('Concurrent new record');
		$this->expectException(InvalidImportException::class);
		$service->commit($bytes, 'test-ods-stale', $preview['revision'], [['row' => 2, 'clear' => []]], 'admin', $preview['taxonomySignature']);
	}
	public function testALookalikeRowImportsBesideAnInvalidOne(): void {
		$this->place('ODS lookalike without coordinates', ['geometry' => null, 'address' => 'Calle Uno 123']);
		$slug = 'test-ods-' . bin2hex(random_bytes(4));
		$this->datasets[] = $slug;
		$bytes = OdsWorkbook::write(['Activos' => [array_values(OdsAssets::COLUMNS),
			['', '', 'ODS lookalike without coordinates', 'salud', 'otro', '', '', 'Calle Uno 123'],
			['', '', 'ODS incomplete coordinate', 'salud', 'otro', '-33.52', '']]]);
		$service = Server::get(OdsImportService::class);
		$preview = $service->preview($bytes, $slug);
		self::assertSame('invalid', $preview['rows'][1]['status']);
		$batch = $service->commit($bytes, $slug, $preview['revision'], [['row' => 2, 'clear' => []]], 'admin', $preview['taxonomySignature']);
		self::assertSame(1, $batch->getCreated());
	}

	public function testRowsWithTheSameIdAreRefused(): void {
		$service = Server::get(OdsImportService::class);
		$id = $this->place('ODS repeated ID');
		$table = OdsWorkbook::read(Server::get(ExportService::class)->export([$id], 'ods', false)['body']);
		$table[] = $table[1];
		$preview = $service->preview(OdsWorkbook::write(['Activos' => $table]), 'test-ods-repeated-id');
		self::assertSame(['invalid', 'invalid'], array_column($preview['rows'], 'status'));
	}

	public function testExplicitClearingIsReversibleAndOtherFieldsStay(): void {
		$id = $this->place('ODS clear', ['phone' => '+56911111111', 'notes' => 'Keep this note']);
		$bytes = Server::get(ExportService::class)->export([$id], 'ods', false)['body'];
		$slug = 'test-ods-' . bin2hex(random_bytes(4));
		$this->datasets[] = $slug;
		$service = Server::get(OdsImportService::class);
		$preview = $service->preview($bytes, $slug);
		$batch = $service->commit($bytes, $slug, $preview['revision'], [['row' => 2, 'clear' => ['phone']]], 'admin', $preview['taxonomySignature']);
		$feature = Server::get(FeatureMapper::class)->find($id);
		self::assertNull($feature->getPhone());
		self::assertSame('Keep this note', $feature->getNotes());
		Server::get(RevertService::class)->revert((int)$batch->getId(), 'admin');
		self::assertSame('+56911111111', Server::get(FeatureMapper::class)->find($id)->getPhone());
	}

	public function testForeignAndStaleExportIdsAreInvalidBeforeCommit(): void {
		$id = $this->place('ODS stale export');
		$bytes = Server::get(ExportService::class)->export([$id], 'ods', false)['body'];
		$current = Server::get(FeatureMapper::class)->find($id)->toClient();
		Server::get(FeatureService::class)->update($id, array_replace($current, ['name' => 'Changed since export']));
		$service = Server::get(OdsImportService::class);
		$preview = $service->preview($bytes, 'test-ods-stale-export');
		self::assertSame('invalid', $preview['rows'][0]['status']);
		self::assertStringContainsString('exportación', $preview['rows'][0]['errors'][0]);
		$table = OdsWorkbook::read($bytes);
		$table[1][0] = 'another-installation:1';
		$preview = $service->preview(OdsWorkbook::write(['Activos' => $table]), 'test-ods-foreign');
		self::assertSame('invalid', $preview['rows'][0]['status']);
		self::assertStringContainsString('instalación', $preview['rows'][0]['errors'][0]);
	}

	public function testClassificationCanBeCorrectedWithoutWritingTheRegistry(): void {
		$bytes = OdsWorkbook::write(['Activos' => [array_values(OdsAssets::COLUMNS),
			['', '', 'ODS classification correction', 'not a category', 'not a subcategory']]]);
		$service = Server::get(OdsImportService::class);
		$preview = $service->preview($bytes, 'test-ods-correction');
		self::assertSame('invalid', $preview['rows'][0]['status']);
		$choice = $preview['classifications'][0];
		$corrected = $service->preview($bytes, 'test-ods-correction', [2 => $choice['id']]);
		self::assertSame('new', $corrected['rows'][0]['status']);
		self::assertSame($choice['id'], $corrected['rows'][0]['input']['subcategoryId']);
		self::assertSame($preview['revision'], Server::get(FeatureService::class)->currentRevision());
		$this->expectException(InvalidImportException::class);
		$service->preview($bytes, 'test-ods-correction', [2 => PHP_INT_MAX]);
	}

	public function testSpreadsheetEditsKeepSourceProvenanceAndSurviveSourceReimport(): void {
		$slug = 'test-ods-' . bin2hex(random_bytes(4));
		$this->datasets[] = $slug;
		$source = json_encode(['type' => 'FeatureCollection', 'features' => [[
			'type' => 'Feature', 'id' => 'source-ods-local', 'geometry' => null,
			'properties' => ['name' => 'ODS original source', 'category' => 'salud', 'subcategory' => 'otro'],
		]]]);
		$imports = Server::get(\OCA\Territorio\Service\ImportService::class);
		$imports->importFile($source, 'source.geojson', $slug);
		$dataset = Server::get(\OCA\Territorio\Db\DatasetMapper::class)->findBySlug($slug);
		$original = array_values(Server::get(FeatureMapper::class)->findByDataset((int)$dataset->getId()))[0];
		$id = (int)$original->getId();
		$official = $original->getOfficial();
		$service = Server::get(OdsImportService::class);
		foreach (['ODS local correction', 'ODS second local correction'] as $name) {
			$table = OdsWorkbook::read(Server::get(ExportService::class)->export([$id], 'ods', false)['body']);
			$table[1][2] = $name;
			$bytes = OdsWorkbook::write(['Activos' => $table]);
			$preview = $service->preview($bytes, $slug);
			self::assertSame('update', $preview['rows'][0]['status']);
			$service->commit($bytes, $slug, $preview['revision'], [['row' => 2]], 'admin', $preview['taxonomySignature']);
			$current = Server::get(FeatureMapper::class)->find($id);
			self::assertTrue($current->getOverridden());
			self::assertSame($official, $current->getOfficial());
			$imports->importFile($source, 'source.geojson', $slug);
			self::assertSame($name, Server::get(FeatureMapper::class)->find($id)->getName());
		}
	}

	public function testTaxonomyChangeInvalidatesPreviewWithoutARegistryRevision(): void {
		$slug = 'test-ods-' . bin2hex(random_bytes(4));
		$this->datasets[] = $slug;
		$bytes = OdsWorkbook::write(['Activos' => [array_values(OdsAssets::COLUMNS),
			['', '', 'ODS taxonomy stale', 'salud', 'otro']]]);
		$service = Server::get(OdsImportService::class);
		$taxonomy = Server::get(\OCA\Territorio\Service\TaxonomyService::class);
		$category = array_values(array_filter($taxonomy->tree(), static fn ($c) => $c['slug'] === 'salud'))[0];
		$preview = $service->preview($bytes, $slug);
		try {
			$taxonomy->renameCategory('salud', 'Salud ODS temporal');
			self::assertSame($preview['revision'], Server::get(FeatureService::class)->currentRevision());
			try {
				$service->commit($bytes, $slug, $preview['revision'], [['row' => 2]], 'admin', $preview['taxonomySignature']);
				self::fail('A changed taxonomy must invalidate the reviewed classification');
			} catch (InvalidImportException $e) {
				self::assertStringContainsString('clasificación cambió', $e->getMessage());
			}
		} finally {
			$taxonomy->renameCategory('salud', $category['label']);
		}
	}

	public function testUndoSpreadsheetCorrectionRestoresSourceStewardship(): void {
		$slug = 'test-ods-' . bin2hex(random_bytes(4));
		$this->datasets[] = $slug;
		$source = ['type' => 'FeatureCollection', 'features' => [[
			'type' => 'Feature', 'id' => 'source-ods-undo', 'geometry' => null,
			'properties' => ['name' => 'ODS original source', 'category' => 'salud', 'subcategory' => 'otro'],
		]]];
		$imports = Server::get(\OCA\Territorio\Service\ImportService::class);
		$imports->importFile(json_encode($source), 'source.geojson', $slug);
		$dataset = Server::get(\OCA\Territorio\Db\DatasetMapper::class)->findBySlug($slug);
		$mapper = Server::get(FeatureMapper::class);
		$original = array_values($mapper->findByDataset((int)$dataset->getId()))[0];
		$id = (int)$original->getId();
		self::assertFalse($original->getOverridden());
		$table = OdsWorkbook::read(Server::get(ExportService::class)->export([$id], 'ods', false)['body']);
		$table[1][2] = 'ODS local correction';
		$bytes = OdsWorkbook::write(['Activos' => $table]);
		$service = Server::get(OdsImportService::class);
		$preview = $service->preview($bytes, $slug);
		$batch = $service->commit($bytes, $slug, $preview['revision'], [['row' => 2]], 'admin', $preview['taxonomySignature']);
		self::assertTrue($mapper->find($id)->getOverridden());

		$reverts = Server::get(RevertService::class);
		$undo = $reverts->revert((int)$batch->getId(), 'admin');
		self::assertSame('ODS original source', $mapper->find($id)->getName());
		self::assertFalse($mapper->find($id)->getOverridden());
		$redo = $reverts->revert((int)$undo->getId(), 'admin');
		self::assertSame('ODS local correction', $mapper->find($id)->getName());
		self::assertTrue($mapper->find($id)->getOverridden());
		$reverts->revert((int)$redo->getId(), 'admin');
		$source['features'][0]['properties']['name'] = 'ODS refreshed source';
		$imports->importFile(json_encode($source), 'source.geojson', $slug);
		self::assertSame('ODS refreshed source', $mapper->find($id)->getName());
		self::assertFalse($mapper->find($id)->getOverridden());
	}

	/** @return array{0: int, 1: list<list<string>>} a Sector and its exported table */
	private function exportedSector(array $extra = []): array {
		$id = $this->sector('ODS Sector', $extra);
		return [$id, OdsWorkbook::read(Server::get(ExportService::class)->export([$id], 'ods', false)['body'])];
	}

	private function column(string $key): int {
		return array_search($key, array_keys(OdsAssets::COLUMNS), true);
	}

	/** @return array{0: list<list<string>>, 1: array<string,list<string>>} the «Clasificación» rows and each dropdown's values */
	private function classification(string $bytes): array {
		$path = tempnam(sys_get_temp_dir(), 'ods');
		file_put_contents($path, $bytes);
		$zip = new \ZipArchive();
		$zip->open($path);
		// The writer spells each single space as an element.
		$xml = str_replace('<text:s text:c="1"/>', ' ', $zip->getFromName('content.xml'));
		$zip->close();
		unlink($path);
		$document = new \DOMDocument();
		$document->loadXML($xml);
		$xpath = new \DOMXPath($document);
		$rows = [];
		foreach ($xpath->query('//table:table[@table:name="Clasificación"]/table:table-row') as $row) {
			$rows[] = array_map(static fn (\DOMNode $cell): string => $cell->textContent, iterator_to_array($xpath->query('table:table-cell', $row)));
		}
		$choices = [];
		foreach ($xpath->query('//table:content-validation') as $validation) {
			preg_match_all('/"([^"]*)"/', $validation->getAttribute('table:condition'), $values);
			$choices[$validation->getAttribute('table:name')] = $values[1];
		}
		return [$rows, $choices];
	}

	/** One data row under the exported header, with some cells replaced. */
	private function edited(array $table, array $cells): string {
		foreach ($cells as $key => $value) {
			$table[1] = array_replace(array_pad($table[1], count(OdsAssets::COLUMNS), ''), [$this->column($key) => $value]);
		}
		return OdsWorkbook::write(['Activos' => $table]);
	}

	public function testASectorPopulationRoundTripsThroughOdsAndUndoRestoresIt(): void {
		[$id, $table] = $this->exportedSector(['population' => 12430, 'populationDate' => '2026-08-31']);
		self::assertSame(['Población inscrita', 'Al'], array_slice($table[0], -2));
		self::assertSame(['12430', '2026-08-31'], [$table[1][$this->column('population')], $table[1][$this->column('populationDate')]]);
		self::assertSame(['', ''], [$table[1][$this->column('lat')], $table[1][$this->column('lon')]]);
		$geometry = Server::get(FeatureMapper::class)->find($id)->getGeometry();
		$slug = 'test-ods-' . bin2hex(random_bytes(4));
		$this->datasets[] = $slug;
		$service = Server::get(OdsImportService::class);

		// The file's own list holds the Sector it carries, and no other division.
		[$reference, $choices] = $this->classification(Server::get(ExportService::class)->export([$id], 'ods', false)['body']);
		self::assertSame([['division_territorial', 'sector', 'División territorial', 'Sector', 'Una fila de Sector solo actualiza un Sector exportado: conserva su ID.']],
			array_values(array_filter($reference, static fn (array $row): bool => $row[0] === 'division_territorial')));
		self::assertContains('division_territorial', $choices['column3']);
		self::assertContains('sector', $choices['column4']);
		self::assertSame([], array_intersect(['unidad_vecinal', 'custom_area'], $choices['column4']));

		// Unchanged, the sheet proposes nothing.
		self::assertSame([], $service->preview($this->edited($table, []), $slug)['rows'][0]['changes']);

		$bytes = $this->edited($table, ['population' => '13000', 'populationDate' => '2026-09-30']);
		$preview = $service->preview($bytes, $slug);
		self::assertSame(['population', 'populationDate'], array_column($preview['rows'][0]['changes'], 'field'));
		$batch = $service->commit($bytes, $slug, $preview['revision'], [['row' => 2]], 'admin', $preview['taxonomySignature']);
		$stored = Server::get(FeatureMapper::class)->find($id);
		self::assertSame([13000, '2026-09-30'], [$stored->getPopulation(), $stored->getPopulationDate()]);
		self::assertSame($geometry, $stored->getGeometry());

		self::assertSame(1, Server::get(RevertService::class)->revert((int)$batch->getId(), 'admin')->getUpdated());
		$stored = Server::get(FeatureMapper::class)->find($id);
		self::assertSame([12430, '2026-08-31'], [$stored->getPopulation(), $stored->getPopulationDate()]);
	}

	public function testBlankPopulationCellsKeepTheValuesAndClearingRemovesThem(): void {
		[$id, $table] = $this->exportedSector(['population' => 500, 'populationDate' => '2026-08-31']);
		$bytes = $this->edited($table, ['population' => '', 'populationDate' => '']);
		$slug = 'test-ods-' . bin2hex(random_bytes(4));
		$this->datasets[] = $slug;
		$service = Server::get(OdsImportService::class);
		$preview = $service->preview($bytes, $slug);
		$service->commit($bytes, $slug, $preview['revision'], [['row' => 2]], 'admin', $preview['taxonomySignature']);
		self::assertSame(500, Server::get(FeatureMapper::class)->find($id)->getPopulation());

		$table = OdsWorkbook::read(Server::get(ExportService::class)->export([$id], 'ods', false)['body']);
		$bytes = $this->edited($table, []);
		$preview = $service->preview($bytes, $slug);
		$service->commit($bytes, $slug, $preview['revision'], [['row' => 2, 'clear' => ['population', 'populationDate']]], 'admin', $preview['taxonomySignature']);
		$stored = Server::get(FeatureMapper::class)->find($id);
		self::assertSame([null, null], [$stored->getPopulation(), $stored->getPopulationDate()]);
	}

	/** A spreadsheet stores a typed date as a date, whatever it shows. */
	public function testATypedDateCellReadsAsItsDate(): void {
		[, $table] = $this->exportedSector();
		$bytes = $this->edited($table, ['populationDate' => 'FECHA']);
		$path = tempnam(sys_get_temp_dir(), 'ods');
		file_put_contents($path, $bytes);
		$zip = new \ZipArchive();
		$zip->open($path);
		$xml = str_replace('office:value-type="string"><text:p>FECHA', 'office:value-type="date" office:date-value="2026-08-31"><text:p>31-08-26', $zip->getFromName('content.xml'), $count);
		$zip->addFromString('content.xml', $xml);
		$zip->close();
		$bytes = file_get_contents($path);
		unlink($path);

		self::assertSame(1, $count);
		self::assertSame('2026-08-31', Server::get(OdsImportService::class)->preview($bytes, 'test-ods-date')['rows'][0]['input']['populationDate']);
	}

	public function testAPointSectorExportsNoCoordinatesAndItsSheetProposesNothing(): void {
		[, $table] = $this->exportedSector(['geometry' => ['type' => 'Point', 'coordinates' => [-70.58, -33.52]]]);
		self::assertSame(['', ''], [$table[1][$this->column('lat')], $table[1][$this->column('lon')]]);
		$row = Server::get(OdsImportService::class)->preview($this->edited($table, []), 'test-ods-point-sector')['rows'][0];
		self::assertSame(['update', [], []], [$row['status'], $row['errors'], $row['changes']]);
	}

	public function testUndoOnAFormerSectorRestoresTheImportAndKeepsItsPopulation(): void {
		$id = $this->sector('ODS former Sector', ['population' => 800, 'populationDate' => '2026-08-31', 'notes' => 'antes']);
		Server::get(FeatureService::class)->update($id, [
			'name' => 'ODS former Sector',
			'subcategoryId' => $this->subcategoryIdBySlug('colegio'),
			'geometry' => ['type' => 'Point', 'coordinates' => [-70.58, -33.52]],
			'notes' => 'antes',
		]);
		$table = OdsWorkbook::read(Server::get(ExportService::class)->export([$id], 'ods', false)['body']);
		// Off a Sector the figures stay stored and out of the sheet, which proposes nothing.
		self::assertSame(['', ''], [$table[1][$this->column('population')] ?? '', $table[1][$this->column('populationDate')] ?? '']);
		$slug = 'test-ods-' . bin2hex(random_bytes(4));
		$this->datasets[] = $slug;
		$service = Server::get(OdsImportService::class);
		$row = $service->preview($this->edited($table, []), $slug)['rows'][0];
		self::assertSame(['update', [], []], [$row['status'], $row['errors'], $row['changes']]);

		$bytes = $this->edited($table, ['notes' => 'después']);
		$preview = $service->preview($bytes, $slug);
		$batch = $service->commit($bytes, $slug, $preview['revision'], [['row' => 2]], 'admin', $preview['taxonomySignature']);

		self::assertSame(1, Server::get(RevertService::class)->revert((int)$batch->getId(), 'admin')->getUpdated());
		$stored = Server::get(FeatureMapper::class)->find($id);
		self::assertSame(['antes', 800, '2026-08-31'], [$stored->getNotes(), $stored->getPopulation(), $stored->getPopulationDate()]);
	}

	public function testSectorAndPopulationRowErrors(): void {
		[, $sector] = $this->exportedSector();
		$place = OdsWorkbook::read(Server::get(ExportService::class)->export([$this->place('ODS not a Sector')], 'ods', false)['body']);
		$off = 'Quita la población inscrita y su fecha: solo un Sector las tiene.';
		$onlyById = 'Una fila de Sector solo actualiza un Sector exportado: conserva su ID.';
		$noChange = 'No puedes cambiar una fila a Sector ni desde Sector.';
		$cases = [
			[$sector, ['id' => '', 'revision' => ''], $onlyById],
			[$sector, ['lat' => '-33.52', 'lon' => '-70.58'], 'Deja Latitud y Longitud vacías en una fila de Sector.'],
			[$sector, ['category' => 'salud', 'subcategory' => 'otro'], $noChange],
			[$place, ['category' => 'division_territorial', 'subcategory' => 'sector'], $noChange],
			[$place, ['population' => '10'], $off],
			[$place, ['populationDate' => '2026-08-31'], $off],
			[$sector, ['population' => '-1'], 'Escribe la población inscrita como un número entero de 0 a 999999999.'],
		];
		foreach ($cases as $number => [$table, $cells, $message]) {
			$row = Server::get(OdsImportService::class)->preview($this->edited($table, $cells), 'test-ods-errors')['rows'][0];
			self::assertSame(['invalid', [$message]], [$row['status'], $row['errors']], 'case ' . $number);
		}
	}

	public function testOdsExportStillRefusesOtherAreas(): void {
		$custom = $this->sector('ODS área personalizada', ['subcategoryId' => $this->subcategoryIdBySlug('custom_area')]);
		$uv = $this->sector('ODS unidad vecinal', ['subcategoryId' => $this->subcategoryIdBySlug('unidad_vecinal')]);
		foreach ([$custom, $uv] as $id) {
			try {
				Server::get(ExportService::class)->export([$id], 'ods', false);
				self::fail('a record that is not a Sector went into ODS');
			} catch (\OCA\Territorio\Exception\InvalidFeatureException $e) {
				self::assertStringContainsString('Lugares y Sectores', $e->getMessage());
			}
		}
	}
}
