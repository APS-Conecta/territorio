<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Controller;

use APS\Common\Refuses;
use OCA\Territorio\AppInfo\Application;
use OCA\Territorio\Domain\BoundingBox;
use OCA\Territorio\Exception\ServerFaultException;
use OCA\Territorio\Service\OsmSearchAddress;
use OCA\Territorio\Service\OsmSearchService;
use OCP\AppFramework\Controller;
use OCP\AppFramework\Http;
use OCP\AppFramework\Http\Attribute\NoAdminRequired;
use OCP\AppFramework\Http\JSONResponse;
use OCP\IRequest;

/** The search a person runs in OpenStreetMap (ADR-0004). A POST, so that what was typed stays out of the web server's log. */
class OsmSearchController extends Controller {
	use Refuses;

	public function __construct(
		IRequest $request,
		private OsmSearchService $osm,
		private OsmSearchAddress $address,
	) {
		parent::__construct(Application::APP_ID, $request);
	}

	/** The text and the area on screen are all the browser says. Open to every user, like every other read (ADR-0005). */
	#[NoAdminRequired]
	public function search(
		mixed $text = null,
		mixed $south = null,
		mixed $west = null,
		mixed $north = null,
		mixed $east = null,
	): JSONResponse {
		if ($this->address->get() === '') {
			return $this->refuse('La búsqueda en OpenStreetMap está apagada.');
		}
		$text = is_string($text) ? trim($text) : '';
		if ($text === '' || mb_strlen($text) > OsmSearchService::MAX_TEXT) {
			return $this->refuse(sprintf('Escribe qué buscar, en %d caracteres como máximo.', OsmSearchService::MAX_TEXT));
		}
		foreach ([[$south, 90], [$north, 90], [$west, 180], [$east, 180]] as [$degrees, $most]) {
			if (!is_int($degrees) && !is_float($degrees) || !(abs($degrees) <= $most)) {
				return $this->refuse('Indica el área con south, west, north y east.');
			}
		}

		try {
			return new JSONResponse(['rows' => $this->osm->search($text, BoundingBox::fromBounds($south, $west, $north, $east))]);
		} catch (ServerFaultException $e) {
			return new JSONResponse(['message' => $e->getMessage()], Http::STATUS_INTERNAL_SERVER_ERROR);
		}
	}
}
