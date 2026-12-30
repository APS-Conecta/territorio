<template>
	<!--
		Teleported into a Leaflet control in the map's top-right corner: Leaflet
		stacks a corner's controls in the order they are added, and TerritorioMap
		renders its slot after LocateControl, so «Capas» sits under zoom and locate.
	-->
	<Teleport v-if="container" :to="container">
		<div class="territorio-capas-control__stack">
			<NcButton
				class="territorio-capas-control__button"
				:aria-expanded="open ? 'true' : 'false'"
				@click="open = !open">
				<template #icon>
					<NcIconSvgWrapper :path="mdiLayersOutline" />
				</template>
				Capas
			</NcButton>
			<div v-if="open" class="territorio-capas-control__panel">
				<NcCheckboxRadioSwitch
					v-for="division in divisions"
					:key="`division-${division.id}`"
					:modelValue="isSubcategoryVisible(filter, division.id)"
					@update:modelValue="$emit('toggleDivision', division.id)">
					{{ division.label }}
					<span class="territorio-capas-control__count">{{ division.total }}</span>
				</NcCheckboxRadioSwitch>
				<!-- The Categories come after the divisions, at the bottom of the panel. -->
				<NcCheckboxRadioSwitch
					v-for="{ category, total } in categories"
					:key="`category-${category.id}`"
					:modelValue="isCategoryVisible(filter, category)"
					:indeterminate="categoryState(filter, category) === 'some'"
					@update:modelValue="$emit('toggleCategory', category)">
					{{ category.label }}
					<span class="territorio-capas-control__count">{{ total }}</span>
				</NcCheckboxRadioSwitch>
				<!-- Stopped here: it closes the panel, and Leaflet would take the click for one on the map. -->
				<NcButton
					class="territorio-capas-control__edit"
					variant="tertiary"
					alignment="start"
					wide
					@click.stop="editCategories">
					Editar categorías
				</NcButton>
			</div>
		</div>
	</Teleport>
</template>

<script>
import { mdiLayersOutline } from '@mdi/js'
import L from 'leaflet'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcCheckboxRadioSwitch from '@nextcloud/vue/components/NcCheckboxRadioSwitch'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import { categoryState, countsFor, isCategoryVisible, isSubcategoryVisible } from '../filters.js'
import { isDivision, treeOf } from '../taxonomy.js'

/**
 * «Capas»: the one place that toggles what the map shows — one toggle per
 * territorial division, then one per Category, each with how many live
 * Features it holds — ending with «Editar categorías» for the taxonomy editor.
 */
export default {
	name: 'CapasControl',

	components: { NcButton, NcCheckboxRadioSwitch, NcIconSvgWrapper },

	props: {
		map: { type: Object, required: true },
		taxonomy: { type: Array, required: true },
		filter: { type: Object, required: true },
		/** The live Features the counts are taken from, before the toggles apply. */
		features: { type: Array, required: true },
	},

	emits: ['toggleCategory', 'toggleDivision', 'editCategories'],

	data() {
		return {
			container: null,
			open: false,
			mdiLayersOutline,
		}
	},

	computed: {
		/** countsFor's rows by Category id: each carries its total and its Subcategories' totals. */
		counts() {
			return new Map(countsFor(this.features, this.taxonomy).categories.map((row) => [row.id, row]))
		},

		divisions() {
			return this.taxonomy.filter(isDivision).flatMap((category) => this.counts.get(category.id).subcategories)
		},

		categories() {
			return treeOf(this.taxonomy).map((category) => ({ category, total: this.counts.get(category.id).total }))
		},
	},

	mounted() {
		const control = L.control({ position: 'topright' })
		control.onAdd = () => {
			const container = L.DomUtil.create('div', 'territorio-capas-control')
			// Or a click on a toggle clicks the map, and scrolling the panel zooms it.
			L.DomEvent.disableClickPropagation(container)
			L.DomEvent.disableScrollPropagation(container)
			this.container = container
			return container
		}
		control.addTo(this.map)
	},

	methods: {
		categoryState,
		isCategoryVisible,
		isSubcategoryVisible,

		editCategories() {
			this.open = false
			this.$emit('editCategories')
		},
	},
}
</script>

<style scoped>
.territorio-capas-control__stack {
	display: flex;
	flex-direction: column;
	align-items: flex-end;
	gap: var(--default-grid-baseline);
}

.territorio-capas-control__panel {
	width: 260px;
	/* «Editar categorías» is last; with many Categories it scrolls into reach. */
	max-height: calc(100vh - 240px);
	overflow-y: auto;
	padding: calc(2 * var(--default-grid-baseline));
	box-sizing: border-box;
	background: var(--color-main-background);
	color: var(--color-main-text);
	border-radius: var(--border-radius-large);
	box-shadow: 0 4px 16px var(--color-box-shadow);
}

.territorio-capas-control__count {
	margin-inline-start: var(--default-grid-baseline);
	color: var(--color-text-maxcontrast);
}
</style>
