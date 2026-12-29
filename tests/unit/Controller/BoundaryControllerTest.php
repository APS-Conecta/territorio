<?php

declare(strict_types=1);

namespace OCA\Territorio\Tests\Unit\Controller;

use OCA\Territorio\Controller\BoundaryController;
use OCA\Territorio\Service\BoundaryService;
use OCP\AppFramework\Http;
use OCP\IRequest;
use PHPUnit\Framework\MockObject\MockObject;
use PHPUnit\Framework\TestCase;

/** The box arrives as strings off the query string: a trust boundary, tested like one. */
final class BoundaryControllerTest extends TestCase {
	private BoundaryService&MockObject $boundaries;
	private BoundaryController $controller;

	protected function setUp(): void {
		$this->boundaries = $this->createMock(BoundaryService::class);
		$this->controller = new BoundaryController(
			$this->createStub(IRequest::class),
			$this->boundaries,
		);
	}

	public function testAReadableBoxReachesTheService(): void {
		$this->boundaries->expects(self::once())
			->method('inView')
			->with(-33.54, -70.61, -33.51, -70.57)
			->willReturn(['features' => []]);

		$response = $this->controller->inView('-33.54', '-70.61', '-33.51', '-70.57');

		self::assertSame(Http::STATUS_OK, $response->getStatus());
	}

	/** The ordinate check refuses a box it cannot read. */
	public function testAnUnreadableBoxIsStillRefused(): void {
		$this->boundaries->expects(self::never())->method('inView');

		$response = $this->controller->inView('south', '-70.61', '-33.51', '-70.57');

		self::assertSame(Http::STATUS_UNPROCESSABLE_ENTITY, $response->getStatus());
	}
}
