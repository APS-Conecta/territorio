<?php

declare(strict_types=1);

// Nextcloud's coding standard, as its README sets it up (rule 13 of «Estándares de código»).
require_once './vendor/autoload.php';

use Nextcloud\CodingStandard\Config;

$config = new Config();
$config
	->getFinder()
	->ignoreVCSIgnored(true)
	->notPath('build')
	->notPath('l10n')
	->notPath('src')
	// aps-common's copies under vendor/aps/common/src and the OC\Hooks\Emitter stub are synced (the Makefile's
	// aps-sync): the drift check compares them with aps-common's main.
	->notPath('vendor')
	->notPath('tests/stubs/OC/Hooks/Emitter.php')
	->in(__DIR__);
return $config;
