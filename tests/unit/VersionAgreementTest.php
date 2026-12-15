<?php

declare(strict_types=1);

namespace OCA\Territorio\Tests\Unit;

use PHPUnit\Framework\TestCase;

/**
 * The app version is owned by `appinfo/info.xml`, and a release tag must repeat it
 * (`.github/workflows/release.yml`). A bump of info.xml without `occ upgrade` makes
 * every page answer 503. This test only keeps it in the X.Y.Z form; it cannot know
 * whether the bump itself was due.
 */
final class VersionAgreementTest extends TestCase {
	private const ROOT = __DIR__ . '/../..';

	public function testTheOwnerHoldsASemanticVersion(): void {
		self::assertMatchesRegularExpression(
			'/^\d+\.\d+\.\d+$/',
			$this->owner(),
			'appinfo/info.xml does not hold a version of the form X.Y.Z.',
		);
	}

	private function owner(): string {
		return (string)simplexml_load_file(self::ROOT . '/appinfo/info.xml')->version;
	}
}
