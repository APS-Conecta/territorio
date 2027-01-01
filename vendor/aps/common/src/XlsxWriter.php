<?php

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

declare(strict_types=1);

namespace APS\Common;

use InvalidArgumentException;
use RuntimeException;
use ZipArchive;

/**
 * A one-sheet Workbook (.xlsx) written with PHP's own ZipArchive, as {@see XlsxReader} reads it
 * back: recursos-humanos's writer, trimmed to rows of cells.
 *
 * An int or a float is a number. A string is an inline string, whatever it looks like, so Excel
 * keeps «007» and «1:1.000» as typed and runs nothing as a formula: no {@see Csv::text} here.
 */
final class XlsxWriter {
	private const MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main';
	private const RELATIONSHIPS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
	private const PACKAGE = 'http://schemas.openxmlformats.org/package/2006/relationships';
	private const TYPES = 'application/vnd.openxmlformats-officedocument.spreadsheetml';

	/**
	 * Writes the rows to $path; a null or '' cell is left blank.
	 *
	 * @param list<list<string|int|float|null>> $rows
	 * @throws InvalidArgumentException a cell is NaN or an infinity; nothing is written
	 */
	public static function write(string $path, array $rows): void {
		$sheet = self::sheet($rows);
		$zip = new ZipArchive();
		if (@$zip->open($path, ZipArchive::CREATE | ZipArchive::OVERWRITE) !== true) {
			throw new RuntimeException('The Workbook could not be written.');
		}
		$zip->addFromString('[Content_Types].xml', self::xml('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
			. '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
			. '<Default Extension="xml" ContentType="application/xml"/>'
			. '<Override PartName="/xl/workbook.xml" ContentType="' . self::TYPES . '.sheet.main+xml"/>'
			. '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="' . self::TYPES . '.worksheet+xml"/></Types>'));
		$zip->addFromString('_rels/.rels', self::xml('<Relationships xmlns="' . self::PACKAGE . '">'
			. '<Relationship Id="rId1" Type="' . self::RELATIONSHIPS . '/officeDocument" Target="xl/workbook.xml"/></Relationships>'));
		$zip->addFromString('xl/workbook.xml', self::xml('<workbook xmlns="' . self::MAIN . '" xmlns:r="' . self::RELATIONSHIPS . '">'
			. '<sheets><sheet name="Hoja1" sheetId="1" r:id="rId1"/></sheets></workbook>'));
		$zip->addFromString('xl/_rels/workbook.xml.rels', self::xml('<Relationships xmlns="' . self::PACKAGE . '">'
			. '<Relationship Id="rId1" Type="' . self::RELATIONSHIPS . '/worksheet" Target="worksheets/sheet1.xml"/></Relationships>'));
		$zip->addFromString('xl/worksheets/sheet1.xml', $sheet);
		if (!@$zip->close()) {
			throw new RuntimeException('The Workbook could not be written.');
		}
	}

	/** @param list<list<string|int|float|null>> $rows */
	private static function sheet(array $rows): string {
		$xml = '';
		foreach ($rows as $r => $row) {
			$cells = '';
			foreach ($row as $c => $value) {
				if (is_int($value) || is_float($value)) {
					$cells .= sprintf('<c r="%s%d"><v>%s</v></c>', self::column($c + 1), $r + 1, self::number($value));
				} elseif ((string)$value !== '') {
					$cells .= sprintf('<c r="%s%d" t="inlineStr"><is><t xml:space="preserve">%s</t></is></c>', self::column($c + 1), $r + 1, self::text($value));
				}
			}
			$xml .= sprintf('<row r="%d">%s</row>', $r + 1, $cells);
		}
		return self::xml('<worksheet xmlns="' . self::MAIN . "\"><sheetData>$xml</sheetData></worksheet>");
	}

	/** The fewest decimals that read back as the same number, up to PHP's maximum of 53; never an exponent. */
	private static function number(int|float $value): string {
		if (is_int($value)) {
			return (string)$value;
		}
		if (!is_finite($value)) {
			throw new InvalidArgumentException('A cell cannot hold NaN or an infinity.');
		}
		$decimals = 0;
		do {
			$text = sprintf('%.' . $decimals . 'F', $value);
		} while ((float)$text !== $value && ++$decimals <= 53);
		return $text;
	}

	/** 1 → A, 28 → AB. */
	private static function column(int $number): string {
		$letters = '';
		for (; $number > 0; $number = intdiv($number - 1, 26)) {
			$letters = chr(65 + ($number - 1) % 26) . $letters;
		}
		return $letters;
	}

	private static function xml(string $body): string {
		return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' . "\n" . $body;
	}

	/** What XML cannot hold becomes U+FFFD; a bare CR would read back as LF. */
	private static function text(string $value): string {
		return str_replace("\r", '&#13;', htmlspecialchars($value, ENT_XML1 | ENT_QUOTES | ENT_SUBSTITUTE | ENT_DISALLOWED, 'UTF-8'));
	}
}
