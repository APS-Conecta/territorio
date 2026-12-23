<?php

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

declare(strict_types=1);

namespace APS\Common;

/** A Workbook {@see XlsxReader} refuses; the message is the sentence a person reads. */
final class InvalidXlsxException extends \RuntimeException implements Refusal {
}
