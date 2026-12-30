<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

namespace OCA\Territorio\Service;

use OCP\IConfig;
use OCP\ITempManager;
use OverflowException;
use RuntimeException;

/**
 * Gives each OpenStreetMap search its turn, so that no two requests start less than a second apart
 * (spec #467).
 *
 * The next free turn is kept in a locked file: every PHP process shares it with no memory cache, and
 * the system gives the lock back when its holder dies.
 * shortcut: one file per web server, move the turn to the database if an install ever runs on several.
 */
class OsmSearchPace {
	/** How late a search may leave, in nanoseconds like every time here. It is on top of the second between turns. */
	private const MAX_LATE = 100_000_000;
	private const SPACING = 1_000_000_000 + self::MAX_LATE;
	/** A search that waits holds a PHP worker (ADR-0002). */
	private const MAX_WAIT = 5_000_000_000;
	private const DIGITS = 20;

	public function __construct(
		private ITempManager $temp,
		private IConfig $config,
	) {
	}

	/**
	 * Returns when the request may start.
	 *
	 * @throws OverflowException when the turn is too far off to wait for
	 * @throws RuntimeException when no turn can be taken
	 */
	public function wait(): void {
		$latest = hrtime(true) + self::MAX_WAIT;
		do {
			$turn = $this->take($latest);
			usleep((int)ceil(max(0, $turn - hrtime(true)) / 1000));
			// The process may wake too late, when the next turn is another's.
		} while (hrtime(true) > $turn + self::MAX_LATE);
	}

	/** The next free turn, now or later, which is then nobody else's. */
	private function take(int $latest): int {
		$file = fopen($this->temp->getTempBaseDir() . '/territorio-osm-search-' . $this->config->getSystemValueString('instanceid'), 'c+');
		if ($file === false || !flock($file, LOCK_EX)) {
			throw new RuntimeException();
		}

		$now = hrtime(true);
		$next = (int)fread($file, self::DIGITS);
		// No search takes a turn this far off: it is from before the machine, and its clock, started again.
		$turn = $next > $now + self::MAX_WAIT + self::SPACING ? $now : max($now, $next);
		if ($turn > $latest) {
			throw new OverflowException();
		}
		rewind($file);
		if (fwrite($file, sprintf('%0' . self::DIGITS . 'd', $turn + self::SPACING)) !== self::DIGITS) {
			throw new RuntimeException();
		}

		return $turn;
	}
}
