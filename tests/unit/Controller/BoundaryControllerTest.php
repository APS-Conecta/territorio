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

	/** The street search's read passes the service's answer through as it is. */
	public function testNamesIsTheServicesAnswer(): void {
		$places = [
			['name' => 'Pasaje Dos', 'south' => -33.52, 'west' => -70.59, 'north' => -33.52, 'east' => -70.589, 'count' => 1],
		];
		$this->boundaries->expects(self::once())->method('names')->willReturn($places);

		$response = $this->controller->names();

		self::assertSame(Http::STATUS_OK, $response->getStatus());
		self::assertSame($places, $response->getData());
	}

	/** No Cadastral Dataset — production today — is an empty list, not a refusal. */
	public function testNoCadastreIsAnEmptyListNotAnError(): void {
		$this->boundaries->expects(self::once())->method('names')->willReturn([]);

		$response = $this->controller->names();

		self::assertSame(Http::STATUS_OK, $response->getStatus());
		self::assertSame([], $response->getData());
	}
}
