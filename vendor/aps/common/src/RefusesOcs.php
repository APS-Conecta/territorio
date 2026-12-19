<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace APS\Common;

use OCP\AppFramework\Http;
use OCP\AppFramework\Http\DataResponse;

/**
 * The refusal posture (Refuses) inside the OCS envelope: an OCSController
 * answers a submission understood and refused with the same 422 and the
 * same {message} body, which the client reads at ocs.data.message. A
 * DataResponse, because the OCS envelope is not a JSONResponse.
 * OCP-BOUND (DataResponse, Http) and in a file of its own: see Refusal.php's
 * docblock for the tier split and why each name has its own file.
 */
trait RefusesOcs {
	/** A refusal sentence as the body of a 422, inside the OCS envelope. */
	private function refuse(string $message): DataResponse {
		return new DataResponse(['message' => $message], Http::STATUS_UNPROCESSABLE_ENTITY);
	}
}
