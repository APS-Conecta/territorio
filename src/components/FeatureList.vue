<template>
	<NcAppContentList :style="tileInks">
		<div class="territorio-list__header">
			<div class="territorio-list__actions">
				<NcButton
					variant="tertiary"
					:pressed="showRetired"
					@click="$emit('update:showRetired', !showRetired)">
					{{ showRetired ? 'Ver activos' : 'Ver retirados' }}
				</NcButton>
				<NcButton v-if="!showRetired" variant="primary" @click="$emit('create')">
					Agregar
				</NcButton>
			</div>
		</div>

		<!-- Sort and Sector Filter Bar -->
		<div class="territorio-list__sort-bar">
			<label class="territorio-list__sort-label">
				<span>Ordenar:</span>
				<select v-model="sortCriteria" class="territorio-list__select">
					<option value="name:asc">Nombre (A-Z)</option>
					<option value="name:desc">Nombre (Z-A)</option>
					<option value="sector:asc">Sector</option>
					<option value="revision:desc">Más reciente</option>
				</select>
			</label>
			<label v-if="sectors.length > 0" class="territorio-list__sort-label">
				<span>Sector:</span>
				<select :value="sectorId" class="territorio-list__select" @change="$emit('update:sectorId', $event.target.value)">
					<option value="">Todos</option>
					<option v-for="sec in sectors" :key="sec.id" :value="sec.id">
						{{ sec.name }}
					</option>
				</select>
			</label>
		</div>

		<!--
			Three states, not two (L1-28): a retired list that failed to load is
			not a retired list that is empty — «No hay registros retirados» over a
			network failure read as the retirings having been undone.
		-->
		<NcEmptyContent
			v-if="retiredFailed && showRetired && features.length === 0"
			name="No se pudo cargar los registros retirados"
			description="Revisa la conexión e inténtalo de nuevo.">
			<template #icon>
				<svg
					viewBox="0 0 24 24"
					width="64"
					height="64"
					aria-hidden="true">
					<path
						fill="currentColor"
						d="M12 2a7 7 0 0 0-7 7c0 5.25 7 13 7 13s7-7.75 7-13a7 7 0 0 0-7-7Zm0 9.5A2.5 2.5 0 1 1 12 6.5a2.5 2.5 0 0 1 0 5Z" />
				</svg>
			</template>
			<template #action>
				<NcButton @click="$emit('retry')">
					Reintentar
				</NcButton>
			</template>
		</NcEmptyContent>

		<NcEmptyContent
			v-else-if="features.length === 0"
			:name="showRetired ? 'No hay registros retirados' : 'Todavía no hay registros'"
			:description="showRetired
				? 'Lo que se retira del mapa aparece aquí y se puede restaurar.'
				: 'Agrega el primer lugar del territorio: un colegio, una plaza, una junta de vecinos.'">
			<template #icon>
				<svg
					viewBox="0 0 24 24"
					width="64"
					height="64"
					aria-hidden="true">
					<path
						fill="currentColor"
						d="M12 2a7 7 0 0 0-7 7c0 5.25 7 13 7 13s7-7.75 7-13a7 7 0 0 0-7-7Zm0 9.5A2.5 2.5 0 1 1 12 6.5a2.5 2.5 0 0 1 0 5Z" />
				</svg>
			</template>
		</NcEmptyContent>

		<h2 v-if="!showRetired" class="territorio-list__in-view">
			En esta vista · {{ inView.length }} {{ inView.length === 1 ? 'lugar' : 'lugares' }}
		</h2>
		<!-- Rows render a page at a time, as the end of the list comes into sight. -->
		<template v-for="entry in entries.slice(0, shown)" :key="entry.key">
			<NcButton
				v-if="entry.category"
				class="territorio-list__category"
				variant="tertiary"
				alignment="start"
				wide
				:aria-expanded="!folded.includes(entry.category.slug)"
				@click="fold(entry.category.slug)">
				<template #icon>
					<NcIconSvgWrapper :path="folded.includes(entry.category.slug) ? mdiChevronRight : mdiChevronDown" />
				</template>
				{{ entry.category.label }} · {{ entry.category.features.length }}
			</NcButton>
			<NcListItem
				v-else
				:name="entry.feature.name"
				:active="entry.feature.id === selectedId"
				:forceDisplayActions="false"
				@click="$emit('select', entry.feature.id)">
				<template #icon>
					<span class="territorio-list__swatch" v-bind="markFor(entry.feature)">
						<NcIconSvgWrapper :svg="glyphOf(entry.feature)" :size="12" />
					</span>
				</template>
				<template #subname>
					{{ subcategoryLabel(entry.feature) }}<span v-if="entry.feature.geometry === null"> · sin coordenada</span>
				</template>
			</NcListItem>
		</template>
		<div ref="more" class="territorio-list__more" />
	</NcAppContentList>
</template>

<script>
import { mdiChevronDown, mdiChevronRight } from '@mdi/js'
import NcAppContentList from '@nextcloud/vue/components/NcAppContentList'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcEmptyContent from '@nextcloud/vue/components/NcEmptyContent'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import NcListItem from '@nextcloud/vue/components/NcListItem'
import { intersectsArea } from '../areaGeometry.js'
import { sortAssets } from '../assets.js'
import { glyphFor } from '../glyphs.js'
import { swatchFor, TILE_INKS } from '../marks.js'
import { colourOf, indexSubcategories, isSectorSubcategory } from '../taxonomy.js'

// Entries drawn per page: more than any screen holds, so one page fills it.
const PAGE = 100
const UNKNOWN = 'Clasificación desconocida'

export default {
	name: 'FeatureList',

	components: { NcAppContentList, NcButton, NcEmptyContent, NcIconSvgWrapper, NcListItem },

	props: {
		features: { type: Array, required: true },
		taxonomy: { type: Array, required: true },
		divisions: { type: Array, default: () => [] },
		selectedId: { type: Number, default: null },
		showRetired: { type: Boolean, default: false },
		// A failed load of the retired list is not an empty one (L1-28): shown
		// only while the retired list is the one on screen.
		retiredFailed: { type: Boolean, default: false },
		sectorId: { type: [String, Number], default: '' },
		// The View's extent, { south, west, north, east }: what the map shows.
		extent: { type: Object, default: null },
	},

	emits: ['select', 'create', 'retry', 'update:showRetired', 'update:sectorId'],

	setup() {
		return { mdiChevronDown, mdiChevronRight }
	},

	data() {
		return {
			sortCriteria: 'name:asc',
			// The slugs of the Categories whose rows are hidden.
			folded: [],
			// How many entries are drawn so far.
			shown: PAGE,
			// Bound on the root, so each swatch's glyph wears the pin's ink (marks.js).
			tileInks: TILE_INKS,
		}
	},

	computed: {
		subcategories() {
			return indexSubcategories(this.taxonomy)
		},

		sectors() {
			return this.divisions.filter((d) => isSectorSubcategory(this.taxonomy, d.subcategoryId))
		},

		displayFeatures() {
			const [sortBy, sortOrder] = this.sortCriteria.split(':')
			return sortAssets(this.features, { sortBy, sortOrder })
		},

		/** The live Features that intersect the View's extent. */
		inView() {
			if (this.extent === null) {
				return []
			}
			const { south, west, north, east } = this.extent
			const onScreen = { type: 'Polygon', coordinates: [[[west, south], [east, south], [east, north], [west, north], [west, south]]] }
			return this.displayFeatures.filter((feature) => intersectsArea(feature.geometry, onScreen))
		},

		/** The Features in view under each Category, in the taxonomy's order. */
		categories() {
			const categories = new Map(this.taxonomy.map(({ slug, label }) => [slug, { slug, label, features: [] }]))
			this.inView.forEach((feature) => {
				const slug = this.subcategories.get(feature.subcategoryId)?.categorySlug ?? ''
				if (!categories.has(slug)) {
					categories.set(slug, { slug, label: UNKNOWN, features: [] })
				}
				categories.get(slug).features.push(feature)
			})
			return [...categories.values()].filter(({ features }) => features.length > 0)
		},

		/** What the list draws: a heading per Category and its rows, or the Retired records. */
		entries() {
			if (this.showRetired) {
				return this.displayFeatures.map((feature) => ({ key: feature.id, feature }))
			}
			return this.categories.flatMap((category) => [
				{ key: `category-${category.slug}`, category },
				...(this.folded.includes(category.slug) ? [] : category.features.map((feature) => ({ key: feature.id, feature }))),
			])
		},
	},

	mounted() {
		this.observer = new IntersectionObserver(([end]) => {
			if (end.isIntersecting && this.shown < this.entries.length) {
				this.shown += PAGE
			}
		})
		this.observer.observe(this.$refs.more)
	},

	unmounted() {
		this.observer.disconnect()
	},

	methods: {
		/**
		 * The pictogram a record is drawn with: the mark its Category was given
		 * (#46), or the one its slug ships with, or the neutral.
		 *
		 * One lookup rather than a method per field: the list draws a row per
		 * record and both halves come out of the same index entry.
		 *
		 * @param feature
		 */
		glyphOf(feature) {
			const category = this.subcategories.get(feature.subcategoryId)

			return glyphFor(category?.categorySlug ?? null, category?.categoryGlyph ?? null)
		},

		/**
		 * The fallback deliberately does NOT read "Sin clasificar": that is a real
		 * seeded Category, and using its name here would make a broken reference
		 * indistinguishable from a record someone correctly left unclassified.
		 *
		 * @param feature
		 */
		subcategoryLabel(feature) {
			return this.subcategories.get(feature.subcategoryId)?.label ?? UNKNOWN
		},

		fold(slug) {
			this.folded = this.folded.includes(slug) ? this.folded.filter((folded) => folded !== slug) : [...this.folded, slug]
		},

		/**
		 * The mark beside a record: a filled dot, or a ring for a territorial
		 * division — dashed for a Unidad Vecinal, solid for a Sector — so the list
		 * says what the map says (#29). Which it is, is marks.js's decision; what
		 * that looks like is this component's, which is why the class name is
		 * built here and not there.
		 *
		 * @param feature
		 */
		markFor(feature) {
			const { mark, background } = swatchFor(
				this.subcategories.get(feature.subcategoryId)?.slug ?? null,
				colourOf(feature, this.subcategories),
			)

			return { class: `territorio-list__swatch--${mark}`, style: { background } }
		},
	},
}
</script>

<style scoped>
.territorio-list__header {
	display: flex;
	align-items: center;
	justify-content: space-between;
	gap: 12px;
	padding: 8px 12px;
	border-bottom: 1px solid var(--color-border);
}

.territorio-list__actions {
	display: flex;
	gap: 8px;
	align-items: center;
}

.territorio-list__in-view {
	margin: 0;
	padding: 8px 12px 4px;
	color: var(--color-text-maxcontrast);
	font-size: var(--default-font-size);
	font-weight: bold;
}

.territorio-list__more {
	min-height: 1px;
}

.territorio-list__swatch {
	display: flex;
	align-items: center;
	justify-content: center;
	/* The label sits beside it, so this only has to be recognisable as the
	   same mark the pin uses. It stayed at 18/12 while #37 took the pin to
	   26/19 — see `.territorio-pin__dot` in TerritorioMap for why the pin, and
	   only the pin, had to grow: it is the one place a glyph has no label
	   beside it. */
	width: 18px;
	height: 18px;
	border-radius: 50%;
	/* So a ring's border stays inside the 18px a dot occupies and the two line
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

.territorio-list__sort-bar {
	display: flex;
	align-items: center;
	gap: 12px;
	padding: 4px 12px 10px;
	border-bottom: 1px solid var(--color-border);
	font-size: var(--font-size-small);
}

.territorio-list__sort-label {
	display: flex;
	align-items: center;
	gap: 6px;
	color: var(--color-text-maxcontrast);
	font-weight: 500;
}

.territorio-list__select {
	background: var(--color-main-background);
	color: var(--color-main-text);
	border: 1px solid var(--color-border);
	border-radius: 4px;
	font-size: var(--font-size-small);
	padding: 2px 6px;
	cursor: pointer;
}
</style>
