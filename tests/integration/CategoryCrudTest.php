<?php

declare(strict_types=1);

namespace OCA\Territorio\Tests\Integration;

use OCA\Territorio\Db\FeatureMapper;
use OCA\Territorio\Db\Subcategory;
use OCA\Territorio\Db\SubcategoryMapper;
use OCA\Territorio\Exception\InvalidTaxonomyException;
use OCA\Territorio\Migration\EnsureSeedData;
use OCA\Territorio\Service\FeatureService;
use OCA\Territorio\Service\TaxonomyService;
use OCP\AppFramework\Db\DoesNotExistException;
use OCP\DB\QueryBuilder\IQueryBuilder;
use OCP\IDBConnection;
use OCP\Migration\IOutput;
use OCP\Server;

/**
 * Renaming a Category and a Subcategory, observed through the tree the app
 * serves.
 *
 * The primary seam for the taxonomy's write path, per issue #40's Testing
 * Decisions: a unit test with mocked mappers cannot see the unique indexes, the
 * absence of any foreign key from a Feature to its Subcategory, or the fact that
 * "otro" repeats across nearly every Category — which is the whole of the risk
 * here. `RampRepaintTest` is the precedent, including reading back through
 * `TaxonomyService::tree()` rather than the table: a test that asserts against
 * the row it just wrote proves the database works, not that the app does.
 *
 * **Every colour assertion here is relative to the pool the instance is already
 * in** (#134). A long-lived instance carries Categories that are not this
 * suite's to remove — the browser gate leaves one per run, each holding a
 * Retired record, so the Category stays (ADR-0016). So the spares are not a
 * fixture: they are whatever is left. Four tests used to open by asserting a
 * spare was free, and once the eight were held they failed for a reason that
 * had nothing to do with the app.
 *
 * Nothing re-reads those leftovers except the surfaces that read any Category:
 * the Capas panel, the picker and Análisis show them as ordinary clinic
 * Categories on the neutral, which is what ADR-0017 says a Category past the
 * ceiling looks like. `make lint`'s ramp check reads the SEED, never the
 * instance, so they cannot reach it. Only `make instance-clean` clears them, and
 * that does not help for long: the gate makes another on the next run, and a
 * suite that needed the pool clean would be red again within the week.
 */
final class CategoryCrudTest extends IntegrationTestCase {
	/** The Category this test renames. Not one another test paints or counts. */
	private const CATEGORY = 'medioambiente';
	private const SUBCATEGORY = 'punto_limpio';

	/** Labels to put back, keyed "categorySlug" or "categorySlug/subSlug". */
	private array $restore = [];

	/**
	 * Pictograms to put back, keyed by Category slug (#46).
	 *
	 * Separate from `$restore` because null is a value here — "the mark the app
	 * ships for this slug" — and a null in that array would read as "no label
	 * was remembered". A seeded Category left wearing this test's mark would
	 * change what every later run, and the browser gate, sees on the map.
	 *
	 * @var array<string, ?string>
	 */
	private array $restoreGlyphs = [];

	/** @var int[] Subcategories this test added, to be removed afterwards. */
	private array $added = [];

	/** @var int[] Categories this test added, with everything filed under them. */
	private array $addedCategories = [];

	protected function tearDown(): void {
		$taxonomy = Server::get(TaxonomyService::class);
		foreach ($this->restore as $path => $label) {
			$parts = explode('/', $path);
			count($parts) === 1
				? $taxonomy->renameCategory($parts[0], $label)
				: $taxonomy->renameSubcategory($parts[0], $parts[1], $label);
		}
		$this->restore = [];

		foreach ($this->restoreGlyphs as $slug => $glyph) {
			$taxonomy->setCategoryGlyph($slug, $glyph ?? '');
		}
		$this->restoreGlyphs = [];

		// The Features first, which is what the parent does: one of them may be
		// filed under a Subcategory removed just below, and nothing in the schema
		// would catch the orphan (issue #40).
		parent::tearDown();

		$db = Server::get(IDBConnection::class);

		if ($this->added !== []) {
			// Raw SQL, not `removeSubcategory()`, now that #47 exists: the app's
			// removal is REFUSED while anything is filed under the row, which is
			// the thing several of these tests deliberately arrange — a tidy-up
			// that went through it would fail on exactly the runs that matter.
			// Cleaning up after a test run is not the app (IntegrationTestCase).
			// #134 asked for the opposite and was re-scoped to this, in writing on
			// the issue: `FeatureMapper::delete()` refuses (ADR-0005) and
			// `refuseIfInUse()` counts retired records, so an app-route unwind is
			// refused on exactly the runs that file a record under a fixture.
			// Left behind, each run would add a row the next run's duplicate check
			// would collide with.
			$qb = $db->getQueryBuilder();
			$qb->delete('territorio_subcategory')
				->where($qb->expr()->in('id', $qb->createNamedParameter(
					$this->added, IQueryBuilder::PARAM_INT_ARRAY,
				)))
				->executeStatement();
			$this->added = [];
		}

		if ($this->addedCategories === []) {
			return;
		}

		// Same raw-SQL reason, and it matters more here than for a Subcategory:
		// a Category holds a SPARE COLOUR while it exists (ADR-0017), and the
		// exhaustion test below walks the whole spare list. One run leaving its
		// Categories behind would leave the next run with fewer spares to spend,
		// so the tidying is part of what makes these tests repeatable.
		//
		// Subcategories first: they carry the Category's id and nothing in the
		// schema would catch the orphan (issue #40).
		foreach (['territorio_subcategory' => 'category_id', 'territorio_category' => 'id'] as $table => $column) {
			$qb = $db->getQueryBuilder();
			$qb->delete($table)
				->where($qb->expr()->in($column, $qb->createNamedParameter(
					$this->addedCategories, IQueryBuilder::PARAM_INT_ARRAY,
				)))
				->executeStatement();
		}
		$this->addedCategories = [];
	}

	/**
	 * Add a Subcategory and register it for cleanup.
	 *
	 * Reads the id back out of the tree the service answered with, rather than
	 * being told it: that tree is what the browser swaps in, so a row that is not
	 * in it is a row no screen would show either.
	 *
	 * @return array{0: list<array<string, mixed>>, 1: array<string, mixed>} the served tree and the new Subcategory
	 */
	private function add(string $categorySlug, string $label): array {
		$tree = $this->taxonomy()->addSubcategory($categorySlug, $label);
		$slug = TaxonomyService::slugFor($label);
		$subcategory = $this->servedSub($categorySlug, $slug);
		self::assertNotNull(
			$subcategory,
			"«$label» was added under \"$categorySlug\" but is not served as \"$slug\"",
		);
		$this->added[] = (int)$subcategory['id'];

		return [$tree, $subcategory];
	}

	/**
	 * Add a Category and register it — with everything under it — for cleanup.
	 *
	 * Reads it back out of the tree the service answered with rather than being
	 * told its id, for the reason `add()` above gives: that tree is what the
	 * browser swaps in, so a row missing from it is a row no screen would show.
	 *
	 * @return array{0: list<array<string, mixed>>, 1: array<string, mixed>} the served tree and the new Category
	 */
	private function addCategory(string $label, string $glyph = ''): array {
		$tree = $this->taxonomy()->addCategory($label, $glyph);
		$slug = TaxonomyService::slugFor($label);
		$category = $this->served($slug);
		self::assertNotNull($category, "«$label» was added but is not served as \"$slug\"");
		$this->addedCategories[] = (int)$category['id'];

		return [$tree, $category];
	}

	/**
	 * The spares no Category holds right now, in the order the app hands them out.
	 *
	 * Derived rather than assumed to be all eight: these tests read the dev
	 * instance, where a clinic — or the browser gate — may already hold some of
	 * the spares. A test that hard-coded eight would go red on a correct install,
	 * and the contract it is really asserting is "the next unused one"
	 * (ADR-0017), which this states exactly.
	 *
	 * @return list<string>
	 */
	private function freeSpares(): array {
		// The `spare_failures()` refusal, in the one place every colour assertion
		// below reads from: an empty SPARES would make each of them assert
		// nothing at all, and that is drift in the seed rather than a pool state.
		self::assertNotEmpty(EnsureSeedData::SPARES,
			'the seed ships no spares, so nothing below is measuring anything');

		$taken = array_map(
			static fn (array $category): string => strtolower($category['color']),
			$this->taxonomy()->tree(),
		);

		return array_values(array_filter(
			EnsureSeedData::SPARES,
			static fn (string $spare): bool => !in_array(strtolower($spare), $taken, true),
		));
	}

	/**
	 * The colour the app owes the next Category added: the first free spare, or
	 * the neutral once they are all held (ADR-0017).
	 *
	 * The whole rule, stated where the test can read it — which is what lets
	 * these tests be true on an instance whose pool is already drained (#134).
	 * Every one of them used to open by asserting a spare was free, so on a
	 * long-lived instance four of them failed for a reason that had nothing to
	 * do with the app: the browser gate leaves one Category per run holding a
	 * spare, and the record filed under it ends Retired, so the Category stays
	 * (ADR-0016) and the colour stays out.
	 *
	 * Derived here from `EnsureSeedData::SPARES` and the served tree rather than
	 * asked of the service: an oracle that called the code under test would
	 * agree with it however wrong it was.
	 *
	 * This says nothing about the pool being interesting. What a drained
	 * instance cannot show — that a spare is handed out once, and comes back on
	 * removal — is measured in `TaxonomyColourTest`, where the pool is an input.
	 */
	private function colourOwedToANewCategory(): string {
		return $this->freeSpares()[0] ?? EnsureSeedData::NEUTRAL;
	}

	private function taxonomy(): TaxonomyService {
		return Server::get(TaxonomyService::class);
	}

	/** One Category as the app would serve it right now, or null. */
	private function served(string $slug): ?array {
		foreach ($this->taxonomy()->tree() as $category) {
			if ($category['slug'] === $slug) {
				return $category;
			}
		}

		return null;
	}

	/** One Subcategory of one Category, as served. */
	private function servedSub(string $categorySlug, string $slug): ?array {
		foreach ($this->served($categorySlug)['subcategories'] ?? [] as $subcategory) {
			if ($subcategory['slug'] === $slug) {
				return $subcategory;
			}
		}

		return null;
	}

	/** Remember a label so tearDown puts the instance back as it found it. */
	private function remember(string $path): void {
		$parts = explode('/', $path);
		$node = count($parts) === 1
			? $this->served($parts[0])
			: $this->servedSub($parts[0], $parts[1]);
		self::assertNotNull($node, "the seed should have created \"$path\"");
		$this->restore[$path] = $node['label'];
	}

	/**
	 * Remember a Category's pictogram so tearDown puts it back (#46).
	 *
	 * Its own helper rather than a flag on `remember()`: that one reads a label
	 * out of a node that may be a Subcategory, and a Subcategory has no mark of
	 * its own — it is drawn with its Category's (ADR-0013).
	 */
	private function rememberGlyph(string $slug): void {
		$category = $this->served($slug);
		self::assertNotNull($category, "the seed should have created \"$slug\"");
		self::assertArrayHasKey('glyph', $category,
			'the served tree carries no `glyph` at all, so nothing below asserts anything');
		$this->restoreGlyphs[$slug] = $category['glyph'];
	}

	/** Swallows the repair step's chatter, as RampRepaintTest does. */
	private function silentOutput(): IOutput {
		return new class implements IOutput {
			public function debug(string $message): void {
			}

			public function info($message) {
			}

			public function warning($message) {
			}

			public function startProgress($max = 0) {
			}

			public function advance($step = 1, $description = '') {
			}

			public function finishProgress() {
			}
		};
	}

	public function testACategoryKeepsItsSlugAndItsRecordsWhenItIsRenamed(): void {
		$this->remember(self::CATEGORY);
		$before = $this->served(self::CATEGORY);
		$place = $this->place('Punto limpio de prueba', [
			'subcategoryId' => $this->subcategoryIdBySlug(self::SUBCATEGORY),
		]);

		$this->taxonomy()->renameCategory(self::CATEGORY, 'Medio ambiente y reciclaje');

		$after = $this->served(self::CATEGORY);
		self::assertSame('Medio ambiente y reciclaje', $after['label']);
		self::assertSame($before['slug'], $after['slug'], 'the slug moved, so every record filed under it is adrift');
		self::assertSame($before['id'], $after['id']);
		self::assertSame(
			array_column($before['subcategories'], 'slug'),
			array_column($after['subcategories'], 'slug'),
			'renaming a Category disturbed the Subcategories under it',
		);
		self::assertSame(
			$this->subcategoryIdBySlug(self::SUBCATEGORY),
			(int)Server::get(FeatureMapper::class)->find($place)->getSubcategoryId(),
			'the record is no longer filed where it was',
		);
	}

	public function testASubcategoryKeepsItsSlugAndItsIdWhenItIsRenamed(): void {
		$path = self::CATEGORY . '/' . self::SUBCATEGORY;
		$this->remember($path);
		$before = $this->servedSub(self::CATEGORY, self::SUBCATEGORY);

		$this->taxonomy()->renameSubcategory(self::CATEGORY, self::SUBCATEGORY, 'Punto limpio municipal');

		$after = $this->servedSub(self::CATEGORY, self::SUBCATEGORY);
		self::assertSame('Punto limpio municipal', $after['label']);
		self::assertSame($before['slug'], $after['slug']);
		self::assertSame($before['id'], $after['id'],
			'a Feature travels as a Subcategory id, so a new id is a record pointing at nothing');
	}

	/**
	 * "otro" is in nearly every Category, and the unique index is on
	 * `(category_id, slug)` for exactly that reason. A lookup that forgot the
	 * Category would rename whichever row came first.
	 */
	public function testRenamingASubcategoryLeavesTheSameSlugUnderOtherCategoriesAlone(): void {
		$this->remember(self::CATEGORY . '/otro');
		$elsewhere = $this->servedSub('salud', 'otro');

		$this->taxonomy()->renameSubcategory(self::CATEGORY, 'otro', 'Otro (medioambiente)');

		self::assertSame('Otro (medioambiente)', $this->servedSub(self::CATEGORY, 'otro')['label']);
		self::assertSame($elsewhere['label'], $this->servedSub('salud', 'otro')['label'],
			'the rename reached "otro" under another Category, so it matched on slug alone');
	}

	/**
	 * The seed is idempotent and "does not restore what a clinic renamed"
	 * (EnsureSeedData). That is a promise about an upgrade, and an upgrade is the
	 * one moment nobody is watching — so it is proved here rather than assumed,
	 * by running the repair step in-process the way Nextcloud does.
	 */
	public function testARenameSurvivesAnUpgrade(): void {
		$this->remember(self::CATEGORY);
		$this->remember(self::CATEGORY . '/' . self::SUBCATEGORY);
		$this->taxonomy()->renameCategory(self::CATEGORY, 'Reciclaje');
		$this->taxonomy()->renameSubcategory(self::CATEGORY, self::SUBCATEGORY, 'Punto verde');

		Server::get(EnsureSeedData::class)->run($this->silentOutput());

		self::assertSame('Reciclaje', $this->served(self::CATEGORY)['label'],
			'the seed put the shipped label back over the one the clinic chose');
		self::assertSame('Punto verde', $this->servedSub(self::CATEGORY, self::SUBCATEGORY)['label']);
	}

	/**
	 * «División territorial» is the one the seed ensures row by row rather than
	 * only when the table is empty, so it is the rename most likely to be undone.
	 */
	public function testEvenTheStructuralCategorySurvivesAnUpgrade(): void {
		$this->remember(EnsureSeedData::DIVISIONS_SLUG);
		$this->taxonomy()->renameCategory(EnsureSeedData::DIVISIONS_SLUG, 'División territorial (comuna)');

		Server::get(EnsureSeedData::class)->run($this->silentOutput());

		self::assertSame(
			'División territorial (comuna)',
			$this->served(EnsureSeedData::DIVISIONS_SLUG)['label'],
			'ensureDivisions() matches on slug, so a renamed division must not be restored — '
			. 'and a second row must not appear beside it',
		);
	}

	/** @return list<array{0: string}> */
	public static function blankLabels(): array {
		return [[''], ['   '], ["\t\n"]];
	}

	/** @dataProvider blankLabels */
	public function testABlankLabelIsRefusedAndSaysWhy(string $label): void {
		$before = $this->served(self::CATEGORY)['label'];

		try {
			$this->taxonomy()->renameCategory(self::CATEGORY, $label);
			self::fail('a blank label was accepted, leaving a panel row nothing can be clicked back into');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('vacío', $e->getMessage());
		}

		self::assertSame($before, $this->served(self::CATEGORY)['label'],
			'the refusal still wrote something');
	}

	/** Same refusal for a Subcategory: one rule, and it is the service that holds it. */
	public function testABlankSubcategoryLabelIsRefusedToo(): void {
		$this->expectException(InvalidTaxonomyException::class);

		$this->taxonomy()->renameSubcategory(self::CATEGORY, self::SUBCATEGORY, '  ');
	}

	/**
	 * `label` is VARCHAR(128). Without this the refusal would arrive as the
	 * database's own error through a 500, which names nothing a person can fix.
	 */
	public function testAnOverlongLabelIsRefusedRatherThanTruncatedOrThrown(): void {
		$before = $this->served(self::CATEGORY)['label'];

		try {
			$this->taxonomy()->renameCategory(self::CATEGORY, str_repeat('á', 129));
			self::fail('a 129-character label was accepted into a 128-character column');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('128', $e->getMessage());
		}

		self::assertSame($before, $this->served(self::CATEGORY)['label']);
	}

	public function testRenamingACategoryNobodyHasIsNotFound(): void {
		$this->expectException(DoesNotExistException::class);

		$this->taxonomy()->renameCategory('no-existe', 'Cualquier cosa');
	}

	public function testRenamingASubcategoryNobodyHasIsNotFound(): void {
		$this->expectException(DoesNotExistException::class);

		$this->taxonomy()->renameSubcategory(self::CATEGORY, 'no-existe', 'Cualquier cosa');
	}

	/**
	 * Issue #44: a clinic names something the seed does not have, and it is there
	 * — under the Category it was added to, with a slug nobody typed.
	 */
	public function testAnAddedSubcategoryIsServedUnderItsCategoryWithADerivedSlug(): void {
		[$tree, $subcategory] = $this->add(self::CATEGORY, 'Punto de reciclaje móvil');

		self::assertSame('punto_de_reciclaje_movil', $subcategory['slug']);
		self::assertSame('Punto de reciclaje móvil', $subcategory['label']);
		self::assertGreaterThan(0, $subcategory['id']);
		self::assertSame($this->taxonomy()->tree(), $tree,
			'the add answered with something other than the tree the browser swaps in');
		self::assertNull($this->servedSub('salud', 'punto_de_reciclaje_movil'),
			'the new Subcategory appeared under a Category nobody added it to');
	}

	/**
	 * The acceptance criterion a person would state as "I can use it straight
	 * away". A Feature travels as a Subcategory id, so the id the tree serves has
	 * to be one a record can actually be filed under.
	 */
	public function testARecordCanBeFiledUnderANewSubcategoryStraightAway(): void {
		[, $subcategory] = $this->add(self::CATEGORY, 'Compostaje comunitario');

		$place = $this->place('Compostera de prueba', ['subcategoryId' => (int)$subcategory['id']]);

		self::assertSame(
			(int)$subcategory['id'],
			(int)Server::get(FeatureMapper::class)->find($place)->getSubcategoryId(),
			'the record was not filed under the Subcategory that was just added',
		);
	}

	/**
	 * `terr_subcat_slug_idx` is `(category_id, slug)`, and this is the half of it
	 * that refuses. Asserted on a label that differs only in case and accents,
	 * because the rule is on the DERIVED slug: two rows a person would read as
	 * the same name are the same name.
	 */
	public function testASecondSubcategoryWithTheSameNameInTheSameCategoryIsRefused(): void {
		$this->add(self::CATEGORY, 'Huerta vecinal');

		try {
			$this->taxonomy()->addSubcategory(self::CATEGORY, '  HUERTA VECINAL  ');
			self::fail('a second «Huerta vecinal» was accepted into the same Category');
		} catch (InvalidTaxonomyException $e) {
			self::assertSame('Ya existe una subcategoría con ese nombre en esta categoría.', $e->getMessage());
		}

		self::assertCount(
			1,
			array_filter(
				$this->served(self::CATEGORY)['subcategories'],
				static fn (array $row): bool => $row['slug'] === 'huerta_vecinal',
			),
			'the refusal still wrote a second row, and the index did not stop it',
		);
	}

	/**
	 * #210 for a Subcategory: the slug a rename leaves behind is held within its
	 * Category, so adding the old name there names the renamed row, and that
	 * slug still resolves to it. Every other Category's «Otro» still shows
	 * «Otro», so a lookup that ignored the Category would answer «Ya existe».
	 */
	public function testAddingTheNameARenamedSubcategoryWasCreatedWithNamesTheRowThatHoldsIt(): void {
		$this->remember(self::CATEGORY . '/otro');
		$id = $this->servedSub(self::CATEGORY, 'otro')['id'];
		$this->taxonomy()->renameSubcategory(self::CATEGORY, 'otro', 'Varios');

		try {
			$this->taxonomy()->addSubcategory(self::CATEGORY, 'Otro');
			self::fail('«Otro» was added although «Varios» still holds its slug');
		} catch (InvalidTaxonomyException $e) {
			self::assertSame(
				'Ese nombre está reservado por la subcategoría «Varios» de esta categoría. Elige otro nombre.',
				$e->getMessage(),
			);
		}

		$held = array_values(array_filter(
			$this->served(self::CATEGORY)['subcategories'],
			static fn (array $row): bool => $row['slug'] === 'otro',
		));
		self::assertCount(1, $held, 'the refusal still wrote a second row, and the index did not stop it');
		self::assertSame($id, $held[0]['id'], 'the slug no longer resolves to the renamed Subcategory');
		self::assertSame('Varios', $held[0]['label']);
	}

	/**
	 * A slug is cut at `Text::SLUG_LENGTH` while a label runs to 128 characters,
	 * so two names that differ only past the cut derive one slug. No shown row
	 * carries the second name, so the refusal names the row holding the slug: the
	 * same-name rule is the fold, not the slug.
	 */
	public function testANameThatOnlySharesItsCutSlugNamesTheRowThatHoldsIt(): void {
		$north = 'Taller de reciclaje y compostaje para juntas de vecinos del sector norte';
		$south = 'Taller de reciclaje y compostaje para juntas de vecinos del sector sur';
		$this->add(self::CATEGORY, $north);
		self::assertSame(TaxonomyService::slugFor($north), TaxonomyService::slugFor($south),
			'the two names no longer share a slug, so nothing below is measuring anything');

		try {
			$this->taxonomy()->addSubcategory(self::CATEGORY, $south);
			self::fail('a second row was accepted under a slug already held');
		} catch (InvalidTaxonomyException $e) {
			self::assertSame(
				"Ese nombre está reservado por la subcategoría «{$north}» de esta categoría. Elige otro nombre.",
				$e->getMessage(),
			);
		}

		self::assertCount(1, array_filter(
			$this->served(self::CATEGORY)['subcategories'],
			static fn (array $row): bool => $row['slug'] === TaxonomyService::slugFor($north),
		), 'the refusal still wrote a second row, and the index did not stop it');
	}

	/**
	 * The other half of the same index: the same name under a DIFFERENT Category
	 * is a different thing, which is why "otro" is in nearly all of them. A
	 * unique index on the slug alone would refuse this.
	 */
	public function testTheSameNameUnderADifferentCategoryIsAccepted(): void {
		[, $here] = $this->add(self::CATEGORY, 'Mesa de trabajo');
		[, $elsewhere] = $this->add('salud', 'Mesa de trabajo');

		self::assertSame($here['slug'], $elsewhere['slug']);
		self::assertNotSame($here['id'], $elsewhere['id'],
			'the second add returned the first row, so nothing was created');
	}

	/** @dataProvider blankLabels */
	public function testABlankSubcategoryNameIsRefusedAndNothingIsWritten(string $label): void {
		$before = count($this->served(self::CATEGORY)['subcategories']);

		try {
			$this->taxonomy()->addSubcategory(self::CATEGORY, $label);
			self::fail('a blank name was accepted, leaving a panel row nothing can be read');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('vacío', $e->getMessage());
		}

		self::assertCount($before, $this->served(self::CATEGORY)['subcategories']);
	}

	/**
	 * A name of punctuation trims to something, passes the blank check and then
	 * derives to nothing. Stored, it would be an empty slug — and the next one
	 * would collide with it, so the first anyone would hear of it is a refusal
	 * about a duplicate that reads as nonsense.
	 */
	public function testANameWithNothingToKeyOnIsRefusedRatherThanStoredWithAnEmptySlug(): void {
		$before = count($this->served(self::CATEGORY)['subcategories']);

		try {
			$this->taxonomy()->addSubcategory(self::CATEGORY, '«»');
			self::fail('a name that derives to no slug at all was accepted');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('letra', $e->getMessage());
		}

		self::assertCount($before, $this->served(self::CATEGORY)['subcategories']);
	}

	public function testAddingUnderACategoryNobodyHasIsNotFound(): void {
		$this->expectException(DoesNotExistException::class);

		$this->taxonomy()->addSubcategory('no-existe', 'Cualquier cosa');
	}

	/**
	 * The seed fills the taxonomy only into an empty table, so an added row
	 * should survive — but "should" is what `testARenameSurvivesAnUpgrade` was
	 * written to stop anybody saying, and an upgrade is the moment nobody is
	 * watching.
	 */
	public function testANewSubcategorySurvivesAnUpgrade(): void {
		[, $subcategory] = $this->add(self::CATEGORY, 'Reciclaje vecinal');

		Server::get(EnsureSeedData::class)->run($this->silentOutput());

		$after = $this->servedSub(self::CATEGORY, 'reciclaje_vecinal');
		self::assertNotNull($after, 'the upgrade removed a Subcategory the clinic added');
		self::assertSame($subcategory['id'], $after['id'],
			'the row was rewritten with a new id, so every record filed under it is adrift');
	}

	/**
	 * Issue #45: a clinic names a Category the seed does not have, and it is
	 * there — with a slug nobody typed and a colour nobody chose.
	 *
	 * The colour is pinned to the exact one the app owed it rather than to "some
	 * spare": ADR-0017 says assigning a colour IS taking the next unused one, and
	 * an assertion that merely checks membership passes just as well against an
	 * implementation that always hands out the first.
	 *
	 * Owed, not "the next unused spare", because on an instance holding all eight
	 * the owed colour is the neutral — and that is the same rule, not a weaker
	 * assertion: an implementation handing out a spare somebody already holds
	 * fails here on exactly that instance (#134).
	 */
	public function testAnAddedCategoryIsServedWithADerivedSlugAndTheColourItIsOwed(): void {
		$owed = $this->colourOwedToANewCategory();

		[$tree, $category] = $this->addCategory('Comité de vivienda');

		self::assertSame('comite_de_vivienda', $category['slug']);
		self::assertSame('Comité de vivienda', $category['label']);
		self::assertGreaterThan(0, $category['id']);
		self::assertSame($owed, $category['color'],
			'the Category did not take the colour it was owed (ADR-0017)');
		self::assertSame($this->taxonomy()->tree(), $tree,
			'the add answered with something other than the tree the browser swaps in');
	}

	/**
	 * A Category nothing can be filed under is a Category that reaches neither
	 * the Subcategoría picker nor Análisis — a Feature travels as a Subcategory
	 * id, and both of those surfaces are read off the Subcategories. So a new one
	 * arrives with the «Otro» all eleven seeded Categories carry.
	 */
	public function testAnAddedCategoryArrivesWithASubcategoryARecordCanBeFiledUnder(): void {
		[, $category] = $this->addCategory('Comité de seguridad');

		self::assertCount(1, $category['subcategories'],
			'a Category with no Subcategory cannot appear in the picker and cannot hold a record');
		$subcategory = $category['subcategories'][0];
		self::assertSame('otro', $subcategory['slug']);

		$place = $this->place('Sede de prueba', ['subcategoryId' => (int)$subcategory['id']]);

		self::assertSame(
			(int)$subcategory['id'],
			(int)Server::get(FeatureMapper::class)->find($place)->getSubcategoryId(),
			'a record could not be filed under a Category that had just been added',
		);
	}

	/**
	 * The criterion a person would state as "they do not all come out the same
	 * colour". It is the one an implementation that reads the spare list without
	 * looking at what is already taken gets wrong.
	 *
	 * Asserted as the two colours the app owed, read at the two moments it reads
	 * them, rather than as "different" — because "different" stops being true the
	 * moment the pool is drained, and a Category on the neutral is not a failure:
	 * hue only groups Categories and the glyph identifies them (ADR-0013). What
	 * neither form says anything about on a drained instance is a counter: there
	 * the app owes the neutral twice and every implementation agrees. That
	 * property is measured where the pool is an input (`TaxonomyColourTest`).
	 *
	 * The second read happens AFTER the first add, which is the whole of what
	 * makes two in a row safe: the first is a row by the time the second looks.
	 * So while a spare is free the two are necessarily different, and the
	 * assertion below says which two.
	 */
	public function testTwoCategoriesAddedInARowEachTakeTheColourTheyAreOwed(): void {
		$owedFirst = $this->colourOwedToANewCategory();
		[, $first] = $this->addCategory('Comité de deportes');
		$owedSecond = $this->colourOwedToANewCategory();
		[, $second] = $this->addCategory('Comité de cultura');

		self::assertSame(
			[$owedFirst, $owedSecond],
			[$first['color'], $second['color']],
			'two Categories added in a row did not take the colours the app owed them: '
			. 'a counter has crept in, or the second add did not see the first',
		);
	}

	/**
	 * Spend every spare that is left, then one more.
	 *
	 * Eight is a real ceiling and not a round number (ADR-0017), so what happens
	 * at it is behaviour, not an edge case: the Category is still created, it
	 * takes the neutral, and nothing about that is an error — hue only groups
	 * Categories into families and the glyph identifies them (ADR-0013).
	 *
	 * The whole walk is compared in one assertion rather than spare by spare: an
	 * implementation that handed out the same spare twice would pass every
	 * individual "is a spare" assertion.
	 *
	 * On an instance whose pool is already drained the walk is empty and measures
	 * nothing — which is why the ceiling is crossed TWICE below rather than once.
	 * Name exactly what the second add still says there, because it is narrow: an
	 * implementation that answers the neutral once and then resumes handing out
	 * spares gives that Category one a live Category already holds. It does NOT
	 * catch a counter — past the end of the list a counter answers the neutral
	 * too. Both halves were watched in `TaxonomyColourTest`, whose twin of this
	 * test went red against the first defect and green against the second; the
	 * walk, and the hand-back that does catch a counter, are measured there at
	 * every pool state.
	 */
	public function testWhenTheSparesRunOutTheCategoryIsStillCreatedAndTakesTheNeutral(): void {
		$owed = $this->freeSpares();

		$given = [];
		foreach (array_keys($owed) as $index) {
			[, $category] = $this->addCategory(sprintf('Comité de prueba %d', $index));
			$given[] = $category['color'];
		}
		self::assertSame($owed, $given,
			'the walk down the spare list is not the one the app took: a spare was skipped, '
			. 'handed out twice, or given out in another order');

		[, $overflow] = $this->addCategory('Comité sin color');
		[, $beyond] = $this->addCategory('Comité sin color tampoco');

		self::assertSame(
			[EnsureSeedData::NEUTRAL, EnsureSeedData::NEUTRAL],
			[$overflow['color'], $beyond['color']],
			'with no spare left a Category took something other than the neutral',
		);
		self::assertSame('comite_sin_color', $overflow['slug'],
			'the Category past the ceiling was not created properly — it is still a Category');
		self::assertCount(1, $overflow['subcategories'],
			'the Category past the ceiling arrived without the Subcategory that makes it usable');
	}

	/**
	 * Both halves of the same criterion: the clinic's Category is still there
	 * after an upgrade, and its existence changed nothing about the seeded ones.
	 *
	 * The second half is the one nobody would think to check by hand. `ensureRamp()`
	 * repaints row by row on the OLD colour, and a spare handed to a clinic sits in
	 * the same palette the eleven do — so a guard that matched more loosely would
	 * drag a seeded Category onto a colour a clinic's Category already holds, on an
	 * upgrade, with every other suite green.
	 */
	public function testAnAddedCategorySurvivesAnUpgradeAndLeavesTheSeededElevenUnchanged(): void {
		$before = $this->byslug($this->taxonomy()->tree());

		[, $category] = $this->addCategory('Comité de vivienda social');

		self::assertSame($before, array_diff_key($this->byslug($this->taxonomy()->tree()), [
			$category['slug'] => null,
		]), 'adding a Category changed one that was already there');

		Server::get(EnsureSeedData::class)->run($this->silentOutput());

		$after = $this->byslug($this->taxonomy()->tree());
		self::assertSame($before, array_diff_key($after, [$category['slug'] => null]),
			'the upgrade changed a Category that was already there');
		self::assertArrayHasKey($category['slug'], $after,
			'the upgrade removed a Category the clinic added');
		self::assertSame($category, $after[$category['slug']],
			'the added Category came back repainted, renamed or with a new id');
	}

	/** The served tree keyed by slug, so a comparison does not turn on ordering. */
	private function byslug(array $tree): array {
		return array_column($tree, null, 'slug');
	}

	/**
	 * `terr_cat_slug_idx` is unique on the slug alone — globally, unlike a
	 * Subcategory's — and this is the half that refuses. Asserted on a label
	 * differing only in case and accents, because the rule is on the DERIVED
	 * slug: two names a person reads as the same name are the same name.
	 */
	public function testASecondCategoryWithTheSameNameIsRefused(): void {
		$this->addCategory('Comité de adelanto');
		$before = count($this->taxonomy()->tree());

		try {
			$this->taxonomy()->addCategory('  COMITE DE ADELANTO  ');
			self::fail('a second «Comité de adelanto» was accepted');
		} catch (InvalidTaxonomyException $e) {
			self::assertSame('Ya existe una categoría con ese nombre.', $e->getMessage());
		}

		self::assertCount($before, $this->taxonomy()->tree(),
			'the refusal wrote a Category anyway, and the index did not stop it');
	}

	/**
	 * #210: a rename moves the label and leaves the slug (#40), so the name a
	 * Category was created with still derives a slug that row holds. The refusal
	 * names the row the clinic can see rather than claiming a «Ya existe» no
	 * shown row bears out, and nothing is written.
	 */
	public function testAddingTheNameARenamedCategoryWasCreatedWithNamesTheRowThatHoldsIt(): void {
		$this->remember('religion');
		$this->taxonomy()->renameCategory('religion', 'Culto');
		$before = count($this->taxonomy()->tree());

		try {
			$this->taxonomy()->addCategory('Religión');
			self::fail('«Religión» was added although «Culto» still holds its slug');
		} catch (InvalidTaxonomyException $e) {
			self::assertSame(
				'Ese nombre está reservado por la categoría «Culto». Elige otro nombre.',
				$e->getMessage(),
			);
		}

		self::assertCount($before, $this->taxonomy()->tree(),
			'the refusal wrote a Category anyway, and the index did not stop it');
		self::assertSame('Culto', $this->served('religion')['label'],
			'the slug no longer resolves to the renamed Category');
	}

	/** @dataProvider blankLabels */
	public function testABlankCategoryNameIsRefusedAndNothingIsWritten(string $label): void {
		$before = count($this->taxonomy()->tree());

		try {
			$this->taxonomy()->addCategory($label);
			self::fail('a blank name was accepted, leaving a panel branch nothing can be read');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('vacío', $e->getMessage());
		}

		self::assertCount($before, $this->taxonomy()->tree());
	}

	/**
	 * A name of punctuation passes the blank check and derives to nothing. Stored,
	 * it would be a Category with an empty slug — and the next one would collide
	 * with it, so the first anybody would hear of it is a refusal about a
	 * duplicate that reads as nonsense. Same rule as a Subcategory's, and it is
	 * the service that holds it.
	 */
	public function testACategoryNameWithNothingToKeyOnIsRefused(): void {
		$before = count($this->taxonomy()->tree());

		try {
			$this->taxonomy()->addCategory('«»');
			self::fail('a name that derives to no slug at all was accepted');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('letra', $e->getMessage());
		}

		self::assertCount($before, $this->taxonomy()->tree());
	}

	/**
	 * Issue #47: a Category the clinic does not use leaves — and takes its
	 * Subcategories with it.
	 *
	 * Read back through the served tree rather than the tables, like every other
	 * test here: that tree is what the browser swaps in, so a row still in it is
	 * a row still on every screen.
	 */
	public function testAnUnusedCategoryIsRemovedWithEverythingUnderIt(): void {
		[, $category] = $this->addCategory('Comité que se va');
		$otro = (int)$category['subcategories'][0]['id'];

		$tree = $this->taxonomy()->removeCategory($category['slug']);

		self::assertNull($this->served($category['slug']),
			'the Category is still served after being removed');
		self::assertSame($this->taxonomy()->tree(), $tree,
			'the removal answered with something other than the tree the browser swaps in');
		self::assertNull(
			$this->subcategoryById($otro),
			'the «Otro» under the removed Category was left behind: it points at a Category id '
			. 'nothing answers to, and nothing in the schema would catch it (issue #40)',
		);
	}

	/** A Subcategory goes on its own, and its Category and siblings stay. */
	public function testAnUnusedSubcategoryIsRemovedAndItsSiblingsStay(): void {
		[, $subcategory] = $this->add(self::CATEGORY, 'Punto de acopio temporal');
		$siblings = array_column($this->served(self::CATEGORY)['subcategories'], 'slug');

		$this->taxonomy()->removeSubcategory(self::CATEGORY, $subcategory['slug']);

		self::assertNull($this->servedSub(self::CATEGORY, $subcategory['slug']));
		self::assertNotNull($this->served(self::CATEGORY),
			'removing a Subcategory took its Category with it');
		self::assertSame(
			array_values(array_diff($siblings, [$subcategory['slug']])),
			array_column($this->served(self::CATEGORY)['subcategories'], 'slug'),
			'removing one Subcategory disturbed its siblings',
		);
	}

	/**
	 * ADR-0016: refused while records are filed under it, and NOTHING is
	 * reassigned, retired or destroyed on the person's behalf.
	 *
	 * The last clause is the one asserted hardest. A Category is refused on the
	 * total over every Subcategory under it, so this files the record under a
	 * Subcategory that is NOT the one a naive implementation would look at first.
	 *
	 * Refused again once that record is Retired: a Category holding only Retired
	 * records stays.
	 */
	public function testACategoryHoldingARecordIsRefusedAndNothingIsTouched(): void {
		[, $category] = $this->addCategory('Comité con registros');
		[, $subcategory] = $this->add($category['slug'], 'Sede vecinal');
		$place = $this->place('Sede con registro', ['subcategoryId' => (int)$subcategory['id']]);

		try {
			$this->taxonomy()->removeCategory($category['slug']);
			self::fail('a Category holding a record was removed, orphaning it');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('1 registro clasificado', $e->getMessage());
			self::assertStringContainsString("deja visible solo «{$category['label']}» en Capas.", $e->getMessage(),
				'the refusal says how many but not where to see them, so it is a dead end');
		}

		self::assertNotNull($this->served($category['slug']),
			'the refusal removed the Category anyway');
		$feature = Server::get(FeatureMapper::class)->find($place);
		self::assertSame((int)$subcategory['id'], (int)$feature->getSubcategoryId(),
			'the record was reclassified on the person\'s behalf (ADR-0016 says nothing is)');
		self::assertFalse((bool)$feature->getRetired(),
			'the record was retired alongside — the option ADR-0016 considered and rejected');

		Server::get(FeatureService::class)->retire($place);
		try {
			$this->taxonomy()->removeCategory($category['slug']);
			self::fail('a Category holding only Retired records was removed, orphaning them');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('1 registro clasificado', $e->getMessage());
		}

		self::assertNotNull($this->served($category['slug']),
			'the refusal removed the Category holding only Retired records anyway');
		self::assertSame((int)$subcategory['id'],
			(int)Server::get(FeatureMapper::class)->find($place)->getSubcategoryId(),
			'the Retired record was reclassified on the person\'s behalf');
	}

	/**
	 * The criterion this slice is really about, and the obvious way to get it
	 * wrong: **the count includes retired records, and the display count does
	 * not.**
	 *
	 * Both numbers are measured here, in the same test, against the same
	 * Subcategory — because the failure is not "the count is wrong", it is "the
	 * count that was reused answers a different question". A retired record can
	 * be restored and no foreign key would catch the orphan afterwards, so a
	 * removal that ignored it destroys a record that was only ever put aside.
	 */
	public function testTheRefusalCountsARetiredRecordThatTheDisplayCountDoesNot(): void {
		[, $subcategory] = $this->add(self::CATEGORY, 'Bodega retirada');
		$id = (int)$subcategory['id'];
		$place = $this->place('Bodega que se retiró', ['subcategoryId' => $id]);
		Server::get(FeatureService::class)->retire($place);

		$features = Server::get(FeatureMapper::class);
		self::assertSame(
			0,
			count(array_filter(
				$features->findAll(),
				static fn ($feature): bool => (int)$feature->getSubcategoryId() === $id,
			)),
			'the record is not retired, so this test is not measuring what it claims to',
		);

		try {
			$this->taxonomy()->removeSubcategory(self::CATEGORY, $subcategory['slug']);
			self::fail(
				'a Subcategory holding a RETIRED record was removed: the count was taken from '
				. 'the display read, and restoring that record would now point it at nothing',
			);
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('1 registro clasificado', $e->getMessage());
			self::assertStringContainsString('retirados', $e->getMessage(),
				'the number includes retired records and the sentence does not say so, so it '
				. 'contradicts what the panel shows and reads as a bug');
			self::assertStringContainsString(
				"deja visible solo «{$this->served(self::CATEGORY)['label']}» en Capas y ordena «Tabla» por «Subcategoría».",
				$e->getMessage(),
				'«Capas» has no toggle per Subcategory, so the refusal names a step nobody can follow');
		}

		self::assertSame(1, $features->countBySubcategory([$id]),
			'countBySubcategory() answers the display question rather than the orphan one');
		self::assertNotNull($this->servedSub(self::CATEGORY, $subcategory['slug']));
	}

	/**
	 * «División territorial» can never be removed, and neither can its structural
	 * Subcategories: a Sector and a Unidad Vecinal cannot be saved without one,
	 * and the seed restores them on every upgrade (ADR-0016).
	 *
	 * Refused even though a fresh install may have nothing filed under them — so
	 * this is proved against the real seed rather than assumed from the in-use
	 * guard, which is exactly the case that guard would let through.
	 *
	 * @dataProvider structuralPaths
	 */
	public function testTheTerritorialDivisionAndItsSubcategoriesCannotBeRemoved(?string $subSlug): void {
		try {
			$subSlug === null
				? $this->taxonomy()->removeCategory(EnsureSeedData::DIVISIONS_SLUG)
				: $this->taxonomy()->removeSubcategory(EnsureSeedData::DIVISIONS_SLUG, $subSlug);
			self::fail('the territorial division was removed; the seed will put it back and a '
				. 'Sector saved in between has nothing to be filed under');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('división territorial', $e->getMessage());
		}

		self::assertNotNull($this->served(EnsureSeedData::DIVISIONS_SLUG));
		self::assertCount(3, $this->served(EnsureSeedData::DIVISIONS_SLUG)['subcategories']);
	}

	/** @return array<string, array{0: ?string}> */
	public static function structuralPaths(): array {
		return [
			'the Category itself' => [null],
			'Sector' => ['sector'],
			'Unidad Vecinal' => ['unidad_vecinal'],
			'Custom area' => ['custom_area'],
		];
	}

	/**
	 * ADR-0017: assigning a colour IS taking the next unused spare, derived from
	 * the Categories that exist — so removing one hands its spare back rather
	 * than spending it forever.
	 *
	 * Worth its own test because "the colour comes back" is not something the
	 * removal code does; it is something the removal code must not PREVENT, and
	 * the difference only shows against the real table.
	 *
	 * Here it is the removal against the real table that is being proved, not the
	 * derivation: on an instance holding every spare the colour handed back is
	 * the neutral, and a hand-back of the neutral is not evidence of anything —
	 * every implementation answers with it (#134). The removal still has to have
	 * happened for the second add to mean anything, which is what the assertion
	 * between them is for. The hand-back of a SPARE is measured deterministically
	 * in `TaxonomyColourTest`, where the pool is an input rather than whatever the
	 * instance is carrying.
	 */
	public function testARemovedCategoryHandsTheColourItHeldBack(): void {
		$owed = $this->colourOwedToANewCategory();

		[, $first] = $this->addCategory('Comité efímero');
		self::assertSame($owed, $first['color']);

		$this->taxonomy()->removeCategory($first['slug']);
		self::assertNull($this->served($first['slug']),
			'the removal did not happen, so nothing below is about a hand-back');
		self::assertSame($owed, $this->colourOwedToANewCategory(),
			'the colour the removed Category held is not the one the app owes again');

		[, $second] = $this->addCategory('Comité siguiente');

		self::assertSame($owed, $second['color'],
			'the colour the removed Category held was not offered again: ADR-0017 derives the '
			. 'colour from the Categories that exist, so a counter has crept in somewhere');
	}

	/**
	 * CONTEXT.md: "A Category always carries at least an «Otro» Subcategory… a
	 * Category with none is one nothing can be filed under and one neither the
	 * picker nor Análisis shows."
	 *
	 * Removal is the only path that can reach that state, so the guard belongs
	 * with it. Proved against a Category added here rather than a seeded one,
	 * which all carry an «Otro» plus at least one more.
	 */
	public function testACategoryCannotBeEmptiedOfItsLastSubcategory(): void {
		[, $category] = $this->addCategory('Comité de una sola');
		self::assertCount(1, $category['subcategories'],
			'a new Category should arrive with exactly its «Otro»');

		try {
			$this->taxonomy()->removeSubcategory($category['slug'], 'otro');
			self::fail('the Category was left with no Subcategory: nothing can be filed under '
				. 'it, and it reaches neither the Subcategoría picker nor Análisis');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('única subcategoría', $e->getMessage());
		}

		self::assertCount(1, $this->served($category['slug'])['subcategories']);
	}

	public function testRemovingACategoryNobodyHasIsNotFound(): void {
		$this->expectException(DoesNotExistException::class);

		$this->taxonomy()->removeCategory('no-existe');
	}

	public function testRemovingASubcategoryNobodyHasIsNotFound(): void {
		$this->expectException(DoesNotExistException::class);

		$this->taxonomy()->removeSubcategory(self::CATEGORY, 'no-existe');
	}

	/** One Subcategory row by id, straight off the mapper — or null if it is gone. */
	private function subcategoryById(int $id): ?Subcategory {
		try {
			return Server::get(SubcategoryMapper::class)->find($id);
		} catch (DoesNotExistException) {
			return null;
		}
	}

	/** The whole tree comes back, because that is what the browser swaps in. */
	public function testTheRenameAnswersWithTheWholeServedTree(): void {
		$this->remember(self::CATEGORY);

		$tree = $this->taxonomy()->renameCategory(self::CATEGORY, 'Medioambiente y aseo');

		self::assertSame($this->taxonomy()->tree(), $tree);
		self::assertContains('Medioambiente y aseo', array_column($tree, 'label'));
	}

	/**
	 * Issue #46: the mark a clinic picks is stored against the Category and comes
	 * back through the tree every surface reads.
	 *
	 * Read back through `tree()` and not off the row, like everything else here:
	 * a test that asserts against what it just wrote proves the database works,
	 * not that the app does. The map pin, the Datos list and the Capas legend all
	 * draw from that tree, so a mark that does not reach it reaches none of them.
	 */
	public function testAPictogramPickedWhileNamingACategoryIsServedWithIt(): void {
		[$tree, $category] = $this->addCategory('Comité de vivienda', 'town');

		self::assertSame('town', $category['glyph']);
		self::assertSame($this->taxonomy()->tree(), $tree,
			'the add answered with something other than the tree the browser swaps in');
	}

	/**
	 * «A Category with no chosen mark still draws the neutral fallback rather
	 * than a blank» — which is a promise about NULL reaching the browser. The
	 * eleven the seed ships are all in that state: their pictograms are keyed by
	 * slug in `src/glyphs.js` and no row carries a copy.
	 */
	public function testACategoryNobodyHasPickedForIsServedWithNoMarkAtAll(): void {
		[, $category] = $this->addCategory('Comité sin pictograma');

		self::assertNull($category['glyph'],
			'a Category added without a mark came back carrying one');
		// Every Category, not only the new one: the key has to be in the served
		// tree for the browser to fall back deliberately rather than by accident.
		// Asserted as presence and not as null, because a seeded Category the
		// clinic re-pointed is a real state on a long-lived instance.
		foreach ($this->taxonomy()->tree() as $served) {
			self::assertArrayHasKey('glyph', $served,
				"the served tree carries no `glyph` key for \"{$served['slug']}\"");
		}
		self::assertNull($this->served(EnsureSeedData::DIVISIONS_SLUG)['glyph'],
			'a seeded Category is carrying a stored mark, so the slug-keyed map is being bypassed');
	}

	/** «And changed afterwards» — including back to nothing. */
	public function testTheMarkCanBeChangedAfterwardsAndPutBackToNone(): void {
		[, $category] = $this->addCategory('Comité de cultura', 'town');

		$this->taxonomy()->setCategoryGlyph($category['slug'], 'theatre');
		self::assertSame('theatre', $this->served($category['slug'])['glyph']);

		// The way back from a mark picked in a hurry: the Category returns to the
		// neutral fallback, which is what it drew before anybody picked (ADR-0017).
		$this->taxonomy()->setCategoryGlyph($category['slug'], '');
		self::assertNull($this->served($category['slug'])['glyph'],
			'clearing the mark left something in the column, so the Category still asserts one');
	}

	/**
	 * A seeded Category can be re-pointed too, and the seed must not undo it.
	 *
	 * The same promise `testARenameSurvivesAnUpgrade` makes about a label, and it
	 * is worth making separately: `ensureRamp()` walks the seeded eleven row by
	 * row on an upgrade, and it is the one step that writes to a Category nobody
	 * touched.
	 */
	public function testAMarkChosenForASeededCategorySurvivesAnUpgrade(): void {
		$this->rememberGlyph(self::CATEGORY);

		$this->taxonomy()->setCategoryGlyph(self::CATEGORY, 'recycling');
		Server::get(EnsureSeedData::class)->run($this->silentOutput());

		self::assertSame('recycling', $this->served(self::CATEGORY)['glyph'],
			'the upgrade threw away the pictogram the clinic chose');
	}

	/**
	 * «It survives an upgrade», for the case the criterion is really about: a
	 * Category the clinic added, with the mark it was created with, after the
	 * repair step has run. An upgrade is the one moment nobody is watching.
	 */
	public function testAnAddedCategoryKeepsItsMarkThroughAnUpgrade(): void {
		[, $category] = $this->addCategory('Comité de seguridad vecinal', 'police');

		Server::get(EnsureSeedData::class)->run($this->silentOutput());

		$after = $this->served($category['slug']);
		self::assertNotNull($after, 'the upgrade removed a Category the clinic added');
		self::assertSame($category, $after,
			'the added Category came back repainted, renamed, re-marked or with a new id');
	}

	/**
	 * `glyph` is VARCHAR(64) and the route is open to every user (ADR-0005), so
	 * what arrives is not what the picker sent. A shape this app will not store is
	 * refused with a sentence rather than arriving as the database's own error
	 * through a 500 — the same treatment an over-long label gets.
	 */
	public function testAMarkThisAppWillNotStoreIsRefusedAndNothingIsWritten(): void {
		[, $category] = $this->addCategory('Comité de deportes', 'pitch');

		try {
			$this->taxonomy()->setCategoryGlyph($category['slug'], str_repeat('a', 65));
			self::fail('a 65-character name was accepted into a 64-character column');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('pictograma', $e->getMessage());
		}

		self::assertSame('pitch', $this->served($category['slug'])['glyph'],
			'the refusal still wrote, so the Category lost the mark it had');
	}

	/**
	 * And on the add path, before the row exists: the refusal must not leave a
	 * Category behind that nothing asked for — it would hold a spare colour
	 * (ADR-0017) that nothing hands back until #47.
	 */
	public function testACategoryIsNotCreatedAtAllWhenItsMarkIsRefused(): void {
		$before = count($this->taxonomy()->tree());

		try {
			$this->taxonomy()->addCategory('Comité imposible', '../../etc/passwd');
			self::fail('a name shaped like a path was accepted as a pictogram');
		} catch (InvalidTaxonomyException $e) {
			self::assertStringContainsString('pictograma', $e->getMessage());
		}

		self::assertCount($before, $this->taxonomy()->tree(),
			'the refusal created the Category anyway, and it is holding a spare colour');
		self::assertNull($this->served('comite_imposible'));
	}

	public function testChoosingAMarkForACategoryNobodyHasIsNotFound(): void {
		$this->expectException(DoesNotExistException::class);

		$this->taxonomy()->setCategoryGlyph('no-existe', 'park');
	}

	/** The whole tree comes back, because that is what the browser swaps in. */
	public function testChoosingAMarkAnswersWithTheWholeServedTree(): void {
		[, $category] = $this->addCategory('Comité de adelanto local');

		$tree = $this->taxonomy()->setCategoryGlyph($category['slug'], 'town-hall');

		self::assertSame($this->taxonomy()->tree(), $tree);
	}

	/**
	 * #241: a mark that is not text used to be `(string)`'d on its way in —
	 * `false` to '' (which this door reads as the CLEAR), a list to "Array"
	 * (which the shape check accepted). Refused at the type (#207's accept
	 * list) on the write path the whole panel shares, and the picked mark
	 * survives. The controller that no longer casts is pinned in
	 * CategoryControllerTest; this is the door itself, on the real table.
	 */
	public function testAMarkThatIsNotTextIsRefusedAndThePickedMarkSurvives(): void {
		[, $category] = $this->addCategory('Comité de prueba de pictograma', 'bakery');

		try {
			$this->taxonomy()->setCategoryGlyph($category['slug'], false);
			self::fail('a bool for the mark was accepted');
		} catch (InvalidTaxonomyException $e) {
			self::assertSame('Un campo de texto recibió algo que no es texto.', $e->getMessage());
		}

		self::assertSame('bakery', $this->served($category['slug'])['glyph']);
	}
}
