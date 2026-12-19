<?php

declare(strict_types=1);

namespace APS\Common;

use OCP\AppFramework\Db\DoesNotExistException;
use OCP\AppFramework\Http;
use OCP\AppFramework\Http\JSONResponse;

/**
 * The org's one refusal posture (L2-02): a submission understood and refused
 * is a 422 whose message names what to fix, and a record nobody has is a 404
 * — never a silent 200 and never a 500 a person reading the screen cannot
 * see. Territorio's trait, lifted verbatim: same methods, same defaults,
 * same docblock doctrine — now the one copy every adopter below mixes in.
 * OCP-BOUND (JSONResponse, Http, DoesNotExistException): it ships for the
 * apps' autoloaders, where those classes exist — see Refusal.php's docblock
 * for the tier split and the one documented exception to this package's
 * "depends on no OCP class" rule.
 *
 * Adopters, named because "every controller answers through this trait" was
 * never quite true: territorio's Feature, Boundary, Category, Import,
 * Export, AdminSettings, Changes, Ods; farmacia's Import, Medication,
 * Category, Abastece; estadistica's Admin; totem's Box, Call, Display,
 * Pantalla, Servicio, Stats, Totem, Turno. Outside: territorio's,
 * farmacia's, estadistica's and totem's Page, because a page render has
 * nothing to refuse, and farmacia's Export, which has nothing to refuse
 * either: an empty arsenal is a headings-only planilla, not an error;
 * farmacia's and estadistica's ApiController answer in the OCS envelope,
 * whose 422 is RefusesOcs's. Per-method catches stay where
 * a controller deliberately narrows: territorio's ExportController keeps
 * its InvalidFeatureException for the response type and catches
 * ServerFaultException for the 500 split (L1-08).
 */
trait Refuses {
	/**
	 * One place to turn the service's refusals into status codes, so neither
	 * action repeats the mapping and neither can quietly forget a case.
	 *
	 * @param callable(): array<string, mixed> $action
	 */
	private function attempt(callable $action, string $missing = 'no existe'): JSONResponse {
		try {
			return new JSONResponse($action());
		} catch (Refusal $e) {
			return $this->refuse($e->getMessage());
		} catch (DoesNotExistException) {
			return $this->missing($missing);
		}
	}

	/** A refusal sentence as the body of a 422 — what the form shows. */
	private function refuse(string $message): JSONResponse {
		return new JSONResponse(['message' => $message], Http::STATUS_UNPROCESSABLE_ENTITY);
	}

	/** The not-found answer every missing record shares, guards included. */
	private function missing(string $message = 'no existe'): JSONResponse {
		return new JSONResponse(['message' => $message], Http::STATUS_NOT_FOUND);
	}
}
