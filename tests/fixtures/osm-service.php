<?php

declare(strict_types=1);

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

/**
 * A stand-in for the place search, for OsmSearchTest: `php -S` runs this for every request, and the
 * first part of the path says how it answers. The HTTP client's limits are only proved over a real
 * connection. It writes down each request it receives in the file RECEIVED names.
 */
file_put_contents(getenv('RECEIVED'), json_encode(['uri' => $_SERVER['REQUEST_URI'], 'headers' => getallheaders()]) . "\n", FILE_APPEND);

$answer = (string)file_get_contents(__DIR__ . '/osm-valdivia.json');
[, $how, $size] = explode('/', $_SERVER['REQUEST_URI']);
switch ($how) {
	case 'redirect':
		header('Location: /plain/search', true, 302);
		break;
	case 'refused':
		http_response_code(403);
		echo 'Service text';
		break;
	case 'text':
		echo 'Service text';
		break;
	case 'other':
		echo '{"error": "Service text"}';
		break;
	case 'padded':
		// Spaces after the JSON make up the size the address asks for.
		echo str_pad($answer, (int)$size);
		break;
	case 'ten':
		// Rows enough for one search to be one request.
		$ten = json_decode($answer, true);
		$ten['features'] = array_map(static fn (int $n): array => array_replace_recursive(
			$ten['features'][0],
			['properties' => ['geocoding' => ['osm_id' => $n]]],
		), range(1, 10));
		echo json_encode($ten);
		break;
	case 'slow':
		// As many pieces of a street as one request gives, and not before this long.
		usleep(900_000);
		$piece = json_decode((string)file_get_contents(__DIR__ . '/photon-whole-streets.json'), true)['Arturo Prat']['comuna']['features'][0];
		echo json_encode(['features' => array_map(
			static fn (int $n): array => array_replace_recursive($piece, ['properties' => ['osm_id' => $n]]),
			range(1, 50),
		)]);
		break;
	default:
		echo $answer;
}
