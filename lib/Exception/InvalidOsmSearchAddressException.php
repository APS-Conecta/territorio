<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Exception;

/** Thrown when an address offered for the search in OpenStreetMap is not one the server may ask. */
class InvalidOsmSearchAddressException extends RefusedException {
}
