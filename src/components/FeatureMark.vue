<!--
  - SPDX-FileCopyrightText: 2026 APS Conecta
  - SPDX-License-Identifier: AGPL-3.0-or-later
-->
<!--
	The mark beside a record's name, in the list and on its card: a filled dot, or a
	ring for a territorial division, dashed for a Unidad Vecinal and solid for a Sector,
	so both say what the map says (#29). Which it is, is marks.js's decision; what that
	looks like is this component's.
-->
<template>
	<span
		class="territorio-list__swatch"
		:class="`territorio-list__swatch--${swatch.mark}`"
		:style="{ ...TILE_INKS, background: swatch.background, width: `${size}px`, height: `${size}px` }">
		<NcIconSvgWrapper :svg="glyph" :size="size * 2 / 3" />
	</span>
</template>

<script>
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import { glyphFor } from '../glyphs.js'
import { swatchFor, TILE_INKS } from '../marks.js'
import { colourOf } from '../taxonomy.js'

export default {
	name: 'FeatureMark',

	components: { NcIconSvgWrapper },

	props: {
		// A Feature, or the draft of one.
		feature: { type: Object, required: true },
		// taxonomy.js's index, by Subcategory id.
		subcategories: { type: Map, required: true },
		size: { type: Number, default: 18 },
	},

	setup() {
		return { TILE_INKS }
	},

	computed: {
		subcategory() {
			return this.subcategories.get(this.feature.subcategoryId)
		},

		swatch() {
			return swatchFor(this.subcategory?.slug ?? null, colourOf(this.feature, this.subcategories))
		},

		/**
		 * The mark the record's Category was given (#46), or the one its slug ships
		 * with, or the neutral.
		 */
		glyph() {
			return glyphFor(this.subcategory?.categorySlug ?? null, this.subcategory?.categoryGlyph ?? null)
		},
	},
}
</script>

<style scoped>
.territorio-list__swatch {
	display: flex;
	align-items: center;
	justify-content: center;
	/* The label sits beside it, so this only has to be recognisable as the
	   same mark the pin uses. It stayed at 18/12 while #37 took the pin to
	   26/19 — see `.territorio-pin__dot` in TerritorioMap for why the pin, and
	   only the pin, had to grow: it is the one place a glyph has no label
	   beside it. */
	border-radius: 50%;
	/* So a ring's border stays inside the size a dot occupies and the two line
	   up down the column. */
	box-sizing: border-box;
	/* The map pin's glyph ink (TILE_INKS in marks.js), for the reason the pin
	   wears it: the ramp was validated against white, and the dot underneath is
	   a data colour that does not follow the theme.

	   Set as `color`, not as `fill` on the svg, because NcIconSvgWrapper ships
	   `.icon-vue[data-v-…] svg { fill: currentColor }` at specificity (0,2,1) and
	   a scoped `:deep(svg) { fill: #fff }` compiles to exactly (0,2,1) too. The
	   tie went to whichever stylesheet loaded last, which was the library's, so
	   these glyphs rendered in the theme's dark text colour for as long as the
	   rule existed (#37). Feeding `currentColor` is what the component is built
	   for; out-specifying it would only move the same fight one bump away.

	   Left on the base class rather than on the dot variant: a ring hides its
	   svg outright below, and its border names its own colour. */
	color: var(--territorio-pin-glyph);
}

/*
 * A territorial division draws a ring, not a dot (#29). It follows the THEME,
 * unlike every dot above it, and that is the point: a dot is filled with a data
 * colour, and the division's own `#334155` measured 1.73:1 against the dark
 * background. A ring has no data colour to be illegible in.
 */
.territorio-list__swatch--ring,
.territorio-list__swatch--ring-dashed {
	border: 1.5px solid var(--color-main-text);
}

/* Dashed for a Unidad Vecinal, echoing its dashed hairline on the map; solid
   for a Sector, echoing its solid outline. */
.territorio-list__swatch--ring-dashed {
	border-style: dashed;
}

/* No pictogram inside a ring. A division has no glyph of its own, so it would
   fall back to `circle-stroked` — an outlined circle inside an outlined circle,
   which reads as a bullseye rather than as a boundary. The ring is the mark. */
.territorio-list__swatch--ring :deep(svg),
.territorio-list__swatch--ring-dashed :deep(svg) {
	display: none;
}
</style>
