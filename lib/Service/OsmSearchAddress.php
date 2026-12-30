<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Service;

use OCA\Territorio\AppInfo\Application;
use OCA\Territorio\Exception\InvalidOsmSearchAddressException;
use OCP\IAppConfig;

/** Where the search in OpenStreetMap asks. Empty means the search is off. */
class OsmSearchAddress {
	public function __construct(
		private IAppConfig $appConfig,
	) {
	}

	/** As it is stored, which `occ` can do past {@see self::check()}: whoever asks it checks it first. */
	public function get(): string {
		return trim($this->appConfig->getValueString(Application::APP_ID, OsmSearchService::KEY_URL, OsmSearchService::PUBLIC_SERVICE));
	}

	/** @throws InvalidOsmSearchAddressException */
	public function set(string $address): void {
		$address = trim($address);
		$this->appConfig->setValueString(
			Application::APP_ID,
			OsmSearchService::KEY_URL,
			$address === '' ? '' : self::check($address),
		);
	}

	/**
	 * The address with no slash at its end, if the server may ask it.
	 *
	 * @throws InvalidOsmSearchAddressException
	 */
	public static function check(string $address): string {
		$parts = filter_var($address, FILTER_VALIDATE_URL) === false ? [] : parse_url($address);
		if (!in_array(strtolower($parts['scheme'] ?? ''), ['http', 'https'], true)
			|| isset($parts['user']) || isset($parts['pass']) || isset($parts['query']) || isset($parts['fragment'])) {
			throw new InvalidOsmSearchAddressException(
				'La dirección debe empezar con http:// o https://, sin usuario, contraseña, «?» ni «#».',
			);
		}

		return rtrim($address, '/');
	}
}
