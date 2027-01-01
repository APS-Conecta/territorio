<?php

declare(strict_types=1);

namespace OCA\Territorio\Tests\Unit;

use PHPUnit\Framework\TestCase;

/**
 * What this app is reachable as, from where.
 */
final class RoutesTest extends TestCase {
	/** @return array<string, mixed> */
	private static function routes(): array {
		return require dirname(__DIR__, 2) . '/appinfo/routes.php';
	}

	/**
	 * Every route is a page or an app-internal endpoint the browser calls. The
	 * point of listing them is that adding one to this app is visible here, in a
	 * test somebody has to update on purpose.
	 */
	public function testEveryRouteIsOneTheAppItselfCalls(): void {
		$names = array_column(self::routes()['routes'], 'name');

		self::assertSame([
			'page#index',
			'page#keepLastExtent',
			'feature#create',
			'feature#update',
			'feature#destroy',
			'feature#restore',
			'feature#history',
			'ods#template',
			'ods#preview',
			'ods#revise',
			'ods#commit',
			'import#upload',
			'import#batches',
			'import#revert',
			'boundary#inView',
			'osmSearch#search',
			'osmSearch#places',
			'osmSearch#street',
			'export#plain',
			'export#withContacts',
			'export#history',
			'changes#since',
			'category#create',
			'category#update',
			'category#addSubcategory',
			'category#renameSubcategory',
			'category#destroy',
			'category#destroySubcategory',
			'adminSettings#saveComuna',
			'adminSettings#saveOsmSearch',
		], $names);
	}
}
