<?php

declare(strict_types=1);

namespace OCA\Territorio\Service;

use APS\Common\Text;
use DateTime;
use OCA\Territorio\Db\DatasetMapper;
use OCA\Territorio\Db\Feature;
use OCA\Territorio\Db\FeatureMapper;
use OCA\Territorio\Db\ImportBatch;
use OCA\Territorio\Db\ImportBatchMapper;
use OCA\Territorio\Db\RevisionLog;
use OCA\Territorio\Domain\Geometry;
use OCA\Territorio\Domain\Provenance;
use OCA\Territorio\Exception\InvalidFeatureException;
use OCA\Territorio\Exception\InvalidGeometryException;
use OCA\Territorio\Exception\InvalidImportException;
use OCP\AppFramework\Db\DoesNotExistException;
use OCP\IConfig;
use OCP\IDBConnection;
use Throwable;

/** Reviewed spreadsheet edits reuse the Registry write door and reversible import batches. */
class OdsImportService {
	public function __construct(
		private FeatureMapper $features,
		private FeatureService $writes,
		private TaxonomyService $taxonomy,
		private RevisionLog $revisions,
		private DatasetMapper $datasets,
		private ImportBatchMapper $batches,
		private IDBConnection $db,
		private IConfig $config,
	) {
	}

	public function template(): string {
		return OdsAssets::write([], $this->taxonomy->subcategoryIndex(), false);
	}

	/** Reads and validates; no Dataset or batch is written here. */
	public function preview(string $bytes, string $dataset, array $corrections = []): array {
		if (trim($dataset) === '' || mb_strlen($dataset) > 64) {
			throw new InvalidImportException('Indica un conjunto de datos de hasta 64 caracteres.');
		}
		try {
			if ($this->datasets->findBySlug($dataset)->getBoundary()) {
				throw new InvalidImportException('Elige un conjunto de activos, no uno de fronteras.');
			}
		} catch (DoesNotExistException) {
			// A new collection is created only when the reviewed selection commits.
		}
		$revision = $this->revisions->current();
		$rows = [];
		$ids = [];
		$source = OdsAssets::read($bytes);
		$taxonomy = $this->taxonomy->subcategoryIndex(refresh: true);
		$present = array_column($source, null, 'row');
		foreach ($corrections as $number => $id) {
			if (!is_int($number) || !isset($present[$number]) || !is_int($id) || !isset($taxonomy[$id])
				|| $taxonomy[$id]['category'] === 'division_territorial') {
				throw new InvalidImportException('La corrección de clasificación no es válida. Elige una opción de la lista.');
			}
		}
		foreach ($source as $row) {
			if (isset($corrections[$row['row']])) {
				$pair = $taxonomy[$corrections[$row['row']]];
				$row['values']['category'] = $pair['category'];
				$row['values']['subcategory'] = $pair['subcategory'];
			}
			$entry = ['row' => $row['row'], 'name' => $row['values']['name'] ?? '',
				'status' => 'invalid', 'errors' => [], 'changes' => []];
			try {
				[$id, $input, $current] = $this->prepare($row['values'], $taxonomy);
				$entry += ['id' => $id, 'input' => $input];
				$entry['status'] = $id === null ? 'new' : 'update';
				if ($id !== null) {
					$ids[$id][] = count($rows);
				}
				foreach ($input as $field => $value) {
					$old = $current?->toClient()[$field] ?? null;
					if ($value !== $old) {
						if ($field === 'subcategoryId') {
							$index = $taxonomy;
							$old = isset($index[$old]) ? $index[$old]['categoryLabel'] . ' · ' . $index[$old]['subcategoryLabel'] : null;
							$value = $index[$value]['categoryLabel'] . ' · ' . $index[$value]['subcategoryLabel'];
						}
						$entry['changes'][] = ['field' => $field, 'from' => $old, 'to' => $value];
					}
				}
			} catch (InvalidImportException|InvalidFeatureException|InvalidGeometryException $e) {
				$entry['errors'][] = $e->getMessage();
			}
			$rows[] = $entry;
		}
		foreach ($ids as $indexes) {
			if (count($indexes) > 1) {
				foreach ($indexes as $index) {
					$rows[$index]['status'] = 'invalid';
					$rows[$index]['errors'][] = 'El ID aparece más de una vez. Conserva una sola fila por activo.';
				}
			}
		}
		$classifications = [];
		foreach ($taxonomy as $id => $pair) {
			if ($pair['category'] !== 'division_territorial') {
				$classifications[] = ['id' => $id, 'label' => $pair['categoryLabel'] . ' · ' . $pair['subcategoryLabel']];
			}
		}
		return ['revision' => $revision, 'rows' => $rows, 'clearable' => OdsAssets::OPTIONAL, 'classifications' => $classifications,
			'taxonomySignature' => hash('sha256', json_encode($taxonomy, JSON_THROW_ON_ERROR))];
	}

	/** The whole selected batch commits atomically, or changes nothing. */
	public function commit(string $bytes, string $dataset, int $revision, array $decisions, ?string $actor, string $taxonomySignature, array $corrections = []): ImportBatch {
		$this->db->beginTransaction();
		try {
			if ($this->revisions->lockCurrent() !== $revision) {
				throw new InvalidImportException('El inventario cambió. Vuelve a revisar la planilla antes de importar.');
			}
			$preview = $this->preview($bytes, $dataset, $corrections);
			if (!hash_equals($preview['taxonomySignature'], $taxonomySignature)) {
				throw new InvalidImportException('La clasificación cambió. Vuelve a revisar la planilla antes de importar.');
			}
			$byRow = array_column($preview['rows'], null, 'row');
			$selected = [];
			foreach ($decisions as $decision) {
				$number = is_array($decision) ? ($decision['row'] ?? null) : null;
				if (!is_int($number) || !isset($byRow[$number]) || isset($selected[$number])) {
					throw new InvalidImportException('La selección de filas no es válida.');
				}
				$row = $byRow[$number];
				if ($row['status'] === 'invalid') {
					throw new InvalidImportException('Corrige los errores de la fila ' . $number . ' antes de importarla.');
				}
				$clear = $decision['clear'] ?? [];
				if (!is_array($clear)) {
					throw new InvalidImportException('La selección de campos a borrar no es válida.');
				}
				foreach ($clear as $field) {
					if (!is_string($field) || !in_array($field, OdsAssets::OPTIONAL, true)) {
						throw new InvalidImportException('Solo se pueden borrar campos opcionales.');
					}
					$row['input'][$field] = '';
				}
				$selected[$number] = $row;
			}
			if ($selected === []) {
				throw new InvalidImportException('Selecciona al menos una fila válida.');
			}
			$collection = $this->datasets->findOrCreate($dataset, $dataset);
			$batch = new ImportBatch();
			$batch->setDatasetId((int)$collection->getId());
			$batch->setActor($actor);
			$batch->setStartedAt(new DateTime());
			$batch->setRevisionFrom($revision);
			$batch->setRevisionTo($revision);
			$batch = $this->batches->insert($batch);
			$this->revisions->duringImport((int)$batch->getId(), function () use ($selected, $collection, $batch): void {
				foreach ($selected as $row) {
					if ($row['id'] === null) {
						$this->writes->create($row['input'], new Provenance((int)$collection->getId(),
							'ods:' . bin2hex(random_bytes(16)), $row['input']));
						$batch->setCreated($batch->getCreated() + 1);
					} else {
						// A reviewed spreadsheet edit is a person's correction, not a new cadastre (ADR-0003).
						$this->writes->update($row['id'], $row['input']);
						$batch->setUpdated($batch->getUpdated() + 1);
					}
				}
			});
			$batch->setSkipped(count($preview['rows']) - count($selected));
			$batch->setRevisionTo($this->revisions->current());
			$this->batches->update($batch);
			$this->db->commit();
			return $batch;
		} catch (Throwable $e) {
			$this->db->rollBack();
			throw $e;
		}
	}

	/** @return array{?int, array<string,mixed>, ?Feature} */
	private function prepare(array $values, array $taxonomy): array {
		$id = null;
		$current = null;
		$givenId = $values['id'] ?? '';
		if ($givenId !== '') {
			$prefix = $this->config->getSystemValueString('instanceid') . ':';
			$number = str_starts_with($givenId, $prefix) ? substr($givenId, strlen($prefix)) : '';
			if (!ctype_digit($number) || (int)$number < 1 || (string)(int)$number !== $number) {
				throw new InvalidImportException('El ID no pertenece a esta instalación. Exporta de nuevo el activo.');
			}
			$id = (int)$number;
			try {
				$current = $this->features->find($id);
			} catch (DoesNotExistException) {
				throw new InvalidImportException('El ID no corresponde a un activo existente.');
			}
			if ($current->getRetired()) {
				throw new InvalidImportException('El activo está retirado. Revísalo en el mapa antes de actualizarlo.');
			}
			if ($current->getKind() !== 'place' && !$this->isSector($taxonomy, $current->getSubcategoryId())) {
				throw new InvalidImportException('ODS actualiza solo activos puntuales.');
			}
			if (($values['revision'] ?? '') !== (string)$current->getRevision()) {
				throw new InvalidImportException('El activo cambió desde la exportación. Exporta una copia actualizada.');
			}
		} elseif (($values['revision'] ?? '') !== '') {
			throw new InvalidImportException('Una fila nueva debe dejar ID y Revisión vacíos.');
		}
		$subcategoryId = null;
		foreach ($taxonomy as $key => $pair) {
			// Of the divisions, a spreadsheet reaches only a Sector.
			if ($pair['category'] === 'division_territorial' && !$this->isSector($taxonomy, $key)) {
				continue;
			}
			if ($this->matches($values['category'], $pair['category'], $pair['categoryLabel'])
				&& $this->matches($values['subcategory'], $pair['subcategory'], $pair['subcategoryLabel'])) {
				$subcategoryId = $key;
				break;
			}
		}
		if ($subcategoryId === null) {
			throw new InvalidImportException('Categoría o subcategoría no reconocida. Consulta la hoja Clasificación.');
		}
		$sector = $this->isSector($taxonomy, $subcategoryId);
		if ($current !== null && $sector !== $this->isSector($taxonomy, $current->getSubcategoryId())) {
			throw new InvalidImportException('No puedes cambiar una fila a Sector ni desde Sector.');
		}
		if ($sector && $current === null) {
			throw new InvalidImportException('Una fila de Sector solo actualiza un Sector exportado: conserva su ID.');
		}
		$input = ['name' => $values['name'], 'subcategoryId' => $subcategoryId];
		foreach (OdsAssets::OPTIONAL as $key) {
			if (($values[$key] ?? '') !== '') {
				$input[$key] = $values[$key];
			}
		}
		$lat = $values['lat'] ?? '';
		$lon = $values['lon'] ?? '';
		if ($sector && ($lat !== '' || $lon !== '')) {
			throw new InvalidImportException('Deja Latitud y Longitud vacías en una fila de Sector.');
		}
		if ($lat !== '' || $lon !== '') {
			if (!is_numeric($lat) || !is_numeric($lon)) {
				throw new InvalidImportException('Completa Latitud y Longitud con dos números válidos (punto decimal).');
			}
			$input['geometry'] = json_decode(Geometry::fromArray(['type' => 'Point', 'coordinates' => [(float)$lon, (float)$lat]])->toJson(), true);
		} elseif ($id === null) {
			$input['geometry'] = null;
		}
		$geometry = $input['geometry'] ?? ($current === null ? null : json_decode($current->getGeometry() ?? 'null', true));
		$quality = $values['locationQuality'] ?? '';
		if ($geometry !== null) {
			$quality = $quality !== '' ? $quality : (($current?->getLocationQuality() === 'aproximada' ? 'aproximada' : 'exacta'));
			if (!in_array($quality, ['exacta', 'aproximada'], true)) {
				throw new InvalidImportException('Ubicación debe ser exacta o aproximada cuando hay coordenadas.');
			}
			$input['locationQuality'] = $quality;
		} elseif ($quality !== '' && $quality !== 'sin_coordenada') {
			throw new InvalidImportException('El activo no tiene coordenadas: deja Ubicación vacía o usa sin_coordenada.');
		}
		$this->writes->checkFields($input);
		if (isset($input['population'])) {
			$input['population'] = (int)$input['population'];
		}
		return [$id, $input, $current];
	}

	private function isSector(array $taxonomy, int $subcategoryId): bool {
		$pair = $taxonomy[$subcategoryId] ?? null;
		return OdsAssets::isSector($pair['category'] ?? null, $pair['subcategory'] ?? null);
	}

	private function matches(string $value, string $slug, string $label): bool {
		return Text::fold($value) === Text::fold($slug) || Text::fold($value) === Text::fold($label);
	}
}
