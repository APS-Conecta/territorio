<?php

declare(strict_types=1);

namespace OCA\Territorio\Controller;

use APS\Common\Refuses;
use OCA\Territorio\AppInfo\Application;
use OCA\Territorio\Service\BoundaryService;
use OCP\AppFramework\Controller;
use OCP\AppFramework\Http\Attribute\NoAdminRequired;
use OCP\AppFramework\Http\JSONResponse;
use OCP\IRequest;

/**
 * The Boundary features: the ones in a box, and every one's name, for the
 * street search.
 *
 * Thin over the service, like every other controller here, so an OCS version
 * later is a new file rather than a rewrite (issue #18).
 */
class BoundaryController extends Controller {
	use Refuses;

	public function __construct(
		IRequest $request,
		private BoundaryService $boundaries,
	) {
		parent::__construct(Application::APP_ID, $request);
	}

	/** The live Boundary features within the box asked for. Open to every user, like every other read (ADR-0005). */
	#[NoAdminRequired]
	public function inView(
		string $south = '',
		string $west = '',
		string $north = '',
		string $east = '',
	): JSONResponse {
		foreach ([$south, $west, $north, $east] as $ordinate) {
			if (!is_numeric($ordinate)) {
				return $this->refuse('Indica el área con south, west, north y east.');
			}
		}

		return new JSONResponse($this->boundaries->inView(
			(float)$south,
			(float)$west,
			(float)$north,
			(float)$east,
		));
	}

	/**
	 * Every street the Cadastral Dataset names, once per place — for the street
	 * search, which fetches this once and matches in the browser from then on.
	 *
	 * Open to every user who can open the app, like every other read (ADR-0005).
	 * No parameters, so nothing to refuse: an install with no Cadastral Dataset
	 * answers an empty list, and the search says so in words.
	 */
	#[NoAdminRequired]
	public function names(): JSONResponse {
		return new JSONResponse($this->boundaries->names());
	}
}
