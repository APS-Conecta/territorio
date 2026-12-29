<template>
	<NcAppContentList>
		<!-- Sort and Sector Filter Bar -->
		<div class="territorio-list__sort-bar">
			<NcSelect
				v-model="sortCriteria"
				class="territorio-list__select"
				inputLabel="Ordenar"
				:options="SORTS"
				:reduce="(option) => option.id"
				:clearable="false" />
			<NcSelect
				v-if="sectors.length > 0"
				class="territorio-list__select"
				inputLabel="Sector"
				:options="sectorOptions"
				:modelValue="String(sectorId)"
				:reduce="(option) => option.id"
				:clearable="false"
				@update:modelValue="$emit('update:sectorId', $event)" />
		</div>

		<NcEmptyContent
			v-if="features.length === 0"
			name="Todavía no hay registros">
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

		<h2 class="territorio-list__in-view">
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
					<FeatureMark :feature="entry.feature" :subcategories="subcategories" />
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
import NcSelect from '@nextcloud/vue/components/NcSelect'
import FeatureMark from './FeatureMark.vue'
import { intersectsArea } from '../areaGeometry.js'
import { sortAssets } from '../assets.js'
import { indexSubcategories, isSectorSubcategory } from '../taxonomy.js'

// Entries drawn per page: more than any screen holds, so one page fills it.
const PAGE = 100
const UNKNOWN = 'Clasificación desconocida'
const SORTS = [
	{ id: 'name:asc', label: 'Nombre (A-Z)' },
	{ id: 'name:desc', label: 'Nombre (Z-A)' },
	{ id: 'sector:asc', label: 'Sector' },
	{ id: 'revision:desc', label: 'Más reciente' },
]

export default {
	name: 'FeatureList',

	components: { FeatureMark, NcAppContentList, NcButton, NcEmptyContent, NcIconSvgWrapper, NcListItem, NcSelect },

	props: {
		features: { type: Array, required: true },
		taxonomy: { type: Array, required: true },
		divisions: { type: Array, default: () => [] },
		selectedId: { type: Number, default: null },
		sectorId: { type: [String, Number], default: '' },
		// The View's extent, { south, west, north, east }: what the map shows.
		extent: { type: Object, default: null },
	},

	emits: ['select', 'update:sectorId'],

	setup() {
		return { mdiChevronDown, mdiChevronRight, SORTS }
	},

	data() {
		return {
			sortCriteria: 'name:asc',
			// The slugs of the Categories whose rows are hidden.
			folded: [],
			// How many entries are drawn so far.
			shown: PAGE,
		}
	},

	computed: {
		subcategories() {
			return indexSubcategories(this.taxonomy)
		},

		sectors() {
			return this.divisions.filter((d) => isSectorSubcategory(this.taxonomy, d.subcategoryId))
		},

		sectorOptions() {
			return [{ id: '', label: 'Todos' }, ...this.sectors.map((sector) => ({ id: String(sector.id), label: sector.name }))]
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

		/** What the list draws: a heading per Category and its rows. */
		entries() {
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
	},
}
</script>

<style scoped>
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

.territorio-list__sort-bar {
	display: flex;
	flex-wrap: wrap;
	align-items: end;
	gap: 12px;
	padding: 4px 12px 10px;
	border-bottom: 1px solid var(--color-border);
	font-size: var(--font-size-small);
}

.territorio-list__select {
	flex: 1 1 120px;
	min-width: 0;
}
</style>
