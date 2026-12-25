<?php

// SPDX-FileCopyrightText: 2026 APS Conecta
// SPDX-License-Identifier: AGPL-3.0-or-later

declare(strict_types=1);

namespace APS\Common;

use DOMDocument;
use XMLReader;
use ZipArchive;

/**
 * The first sheet of a Workbook (.xlsx), read with PHP's own ZipArchive and XMLReader, as the
 * rows {@see Csv::rows} would give: recursos-humanos's reader, trimmed to that.
 *
 * Values only: a number is its stored text ('7.5'), a date is Excel's day count, and styles,
 * formulas and number formats are not read. An error cell (#VALUE!, #REF!…) reads as blank in
 * {@see self::rows} and as its code in {@see self::typedRows}.
 */
final class XlsxReader {
	private const NOT_A_WORKBOOK = 'El archivo no es una planilla Excel (.xlsx).';
	private const TOO_BIG = 'La planilla es demasiado grande para leerla (más de 20 MB descomprimida).';
	private const TOO_MANY_CELLS = 'La planilla es demasiado grande para leerla (más de un millón de celdas).';

	/** What a Workbook may inflate to: this refuses a zip bomb, not a Workbook. */
	private const MAX_INFLATED = 20 * 1024 * 1024;
	/** Blank cells count: a few bytes naming a far row or column would otherwise fill the memory. */
	private const MAX_CELLS = 1_000_000;

	private const BLANK = ['text' => '', 'type' => 'blank'];

	/**
	 * A blank cell before the last one in its row is '', a blank row is [null], and blank rows
	 * after the last one with data are left out.
	 *
	 * @return list<list<?string>>
	 * @throws InvalidXlsxException not a Workbook, or one past MAX_INFLATED or MAX_CELLS
	 */
	public static function rows(string $path): array {
		return self::read($path, false);
	}

	/**
	 * The rows of {@see self::rows}, each cell with its type, and an error cell in its place with
	 * its code ('#N/A'). A boolean is '1' or '0', and a date a number, as its style is not read. Text
	 * can be '' (a formula's result); a blank row is one blank cell.
	 *
	 * @return list<list<array{text: string, type: 'number'|'boolean'|'error'|'text'|'blank'}>>
	 * @throws InvalidXlsxException as {@see self::rows}
	 */
	public static function typedRows(string $path): array {
		return self::read($path, true);
	}

	/** @throws InvalidXlsxException */
	private static function read(string $path, bool $typed): array {
		$zip = new ZipArchive();
		if ($zip->open($path, ZipArchive::RDONLY) !== true) {
			throw new InvalidXlsxException(self::NOT_A_WORKBOOK);
		}
		try {
			// libzip gives a part no further than the size it declares, so the sizes added up here
			// bound what is read; the zip:// stream does not.
			$inflated = 0;
			for ($i = 0; $i < $zip->numFiles; $i++) {
				$inflated += (int)($zip->statIndex($i)['size'] ?? 0);
			}
			if ($inflated > self::MAX_INFLATED) {
				throw new InvalidXlsxException(self::TOO_BIG);
			}
			$sheet = $zip->getFromName(self::firstSheet(
				self::part($zip, 'xl/workbook.xml'),
				self::part($zip, 'xl/_rels/workbook.xml.rels'),
			));
			$strings = $zip->getFromName('xl/sharedStrings.xml');
		} finally {
			$zip->close();
		}
		if (!is_string($sheet)) {
			throw new InvalidXlsxException(self::NOT_A_WORKBOOK);
		}

		// A part cut short makes XMLReader stop as at its end: its error must refuse the file.
		$previous = libxml_use_internal_errors(true);
		libxml_clear_errors();
		try {
			$rows = self::sheet($sheet, is_string($strings) ? self::sharedStrings($strings) : [], $typed);
			if (libxml_get_errors() !== []) {
				throw new InvalidXlsxException(self::NOT_A_WORKBOOK);
			}
			return $rows;
		} finally {
			libxml_clear_errors();
			libxml_use_internal_errors($previous);
		}
	}

	/** @throws InvalidXlsxException */
	private static function part(ZipArchive $zip, string $name): string {
		$part = $zip->getFromName($name);
		if (!is_string($part)) {
			throw new InvalidXlsxException(self::NOT_A_WORKBOOK);
		}
		return $part;
	}

	/**
	 * @param list<string> $strings the shared strings
	 * @throws InvalidXlsxException
	 */
	private static function sheet(string $sheet, array $strings, bool $typed): array {
		$reader = self::xml($sheet);
		$blankCell = $typed ? self::BLANK : '';
		$blankRow = [$typed ? self::BLANK : null];
		$rows = [];
		$count = 0;
		$row = 0;
		$cells = [];
		$column = 0;
		$type = '';
		$value = null;
		try {
			while ($reader->read()) {
				if ($reader->nodeType === XMLReader::ELEMENT) {
					switch ($reader->localName) {
						case 'row':
							$row = (int)($reader->getAttribute('r') ?? $row + 1);
							$cells = [];
							$column = 0;
							break;
						case 'c':
							$reference = $reader->getAttribute('r');
							$column = $reference === null ? $column + 1 : self::column($reference);
							$type = $reader->getAttribute('t') ?? 'n';
							$value = null;
							break;
						case 'v':
						case 'is':
							// <is> is an inline string: its text is all of its runs.
							$value = $reader->readString();
							break;
					}
				} elseif ($reader->nodeType === XMLReader::END_ELEMENT) {
					if ($reader->localName === 'c' && $value !== null && ($typed || $type !== 'e')) {
						$text = $type === 's' ? ($strings[(int)$value] ?? '') : $value;
						$cells[$column] = $typed ? self::typed($type, $text) : $text;
					} elseif ($reader->localName === 'row' && $cells !== []) {
						$blank = max(0, $row - 1 - count($rows));
						$width = max(array_keys($cells));
						$count += $blank + $width;
						if ($count > self::MAX_CELLS) {
							throw new InvalidXlsxException(self::TOO_MANY_CELLS);
						}
						for (; $blank > 0; $blank--) {
							$rows[] = $blankRow;
						}
						$dense = [];
						for ($i = 1; $i <= $width; $i++) {
							$dense[] = $cells[$i] ?? $blankCell;
						}
						$rows[] = $dense;
					}
				}
			}
		} finally {
			$reader->close();
		}
		return $rows;
	}

	/** @return array{text: string, type: string} */
	private static function typed(string $saved, string $text): array {
		$type = match ($saved) {
			'n' => 'number',
			'b' => 'boolean',
			'e' => 'error',
			default => 'text',
		};
		// A formula nobody calculated is saved with an empty value: only text can be ''.
		return $text === '' && $type !== 'text' ? self::BLANK : ['text' => $text, 'type' => $type];
	}

	/**
	 * 'AB12' → 28. Excel's last column is XFD: three letters.
	 *
	 * @throws InvalidXlsxException
	 */
	private static function column(string $reference): int {
		if (preg_match('/^([A-Z]{1,3})\d*$/', $reference, $match) !== 1) {
			throw new InvalidXlsxException(self::NOT_A_WORKBOOK);
		}
		$column = 0;
		foreach (str_split($match[1]) as $letter) {
			$column = $column * 26 + ord($letter) - 64;
		}
		return $column;
	}

	/**
	 * The part inside the zip that holds the first sheet, in Workbook order.
	 *
	 * @throws InvalidXlsxException
	 */
	private static function firstSheet(string $workbook, string $relations): string {
		$sheet = self::document($workbook)->getElementsByTagNameNS('*', 'sheet')->item(0);
		// Transitional OOXML, which Excel and LibreOffice write, or Strict.
		$id = $sheet?->getAttributeNS('http://schemas.openxmlformats.org/officeDocument/2006/relationships', 'id')
			?: $sheet?->getAttributeNS('http://purl.oclc.org/ooxml/officeDocument/relationships', 'id');
		foreach (self::document($relations)->getElementsByTagNameNS('*', 'Relationship') as $relation) {
			if ($relation->getAttribute('Id') === $id) {
				$target = $relation->getAttribute('Target');
				// A target is relative to xl/ unless it says otherwise.
				return str_starts_with($target, '/') ? substr($target, 1) : 'xl/' . $target;
			}
		}
		throw new InvalidXlsxException(self::NOT_A_WORKBOOK);
	}

	/**
	 * Each <si> is one string: its text, or the text of its runs. Phonetic guides (<rPh>) are not
	 * part of the text.
	 *
	 * @return list<string>
	 * @throws InvalidXlsxException
	 */
	private static function sharedStrings(string $xml): array {
		$reader = self::xml($xml);
		$strings = [];
		$current = null;
		$phonetic = 0;
		try {
			while ($reader->read()) {
				if ($reader->nodeType === XMLReader::ELEMENT) {
					if ($reader->localName === 'si') {
						if ($reader->isEmptyElement) {
							$strings[] = '';
						} else {
							$current = '';
						}
					} elseif ($reader->localName === 'rPh' && !$reader->isEmptyElement) {
						$phonetic++;
					} elseif ($reader->localName === 't' && $current !== null && $phonetic === 0) {
						$current .= $reader->readString();
					}
				} elseif ($reader->nodeType === XMLReader::END_ELEMENT) {
					if ($reader->localName === 'si') {
						$strings[] = (string)$current;
						$current = null;
					} elseif ($reader->localName === 'rPh') {
						$phonetic--;
					}
				}
			}
		} finally {
			$reader->close();
		}
		return $strings;
	}

	/**
	 * A part, streamed. No network, and entities are left as they are (no LIBXML_NOENT), so a
	 * hostile Workbook cannot reach anything.
	 *
	 * @throws InvalidXlsxException
	 */
	private static function xml(string $xml): XMLReader {
		$reader = new XMLReader();
		if ($xml === '' || $reader->XML($xml, null, LIBXML_NONET | LIBXML_COMPACT) !== true) {
			throw new InvalidXlsxException(self::NOT_A_WORKBOOK);
		}
		return $reader;
	}

	/** @throws InvalidXlsxException */
	private static function document(string $xml): DOMDocument {
		$document = new DOMDocument();
		if ($xml === '' || @$document->loadXML($xml, LIBXML_NONET) !== true) {
			throw new InvalidXlsxException(self::NOT_A_WORKBOOK);
		}
		return $document;
	}
}
