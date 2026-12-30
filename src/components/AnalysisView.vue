<template>
	<div class="territorio-analisis">
		<header class="territorio-analisis__header">
			<MenuButton />
			<h2>Análisis</h2>
			<div class="territorio-analisis__actions">
				<NcButton :disabled="summary.total === 0" @click="$emit('showTabla')">
					Ver en la tabla
				</NcButton>
				<NcButton variant="primary" :disabled="summary.total === 0" @click="$emit('showMap')">
					Ver en el mapa
				</NcButton>
			</div>
		</header>

		<form class="territorio-analisis__filters" aria-label="Filtros de Análisis" @submit.prevent>
			<div class="territorio-analisis__filter-grid">
				<NcSelect
					v-for="key in ['categoryId', 'areaId']"
					:key="key"
					class="territorio-analisis__select"
					v-bind="pickerProps(key)"
					@update:modelValue="update(key, $event.id)" />
				<NcButton class="territorio-analisis__more" :aria-expanded="String(more)" @click="more = !more">
					<template #icon>
						<NcIconSvgWrapper :path="mdiFilterVariant" />
					</template>
					{{ more ? 'Menos filtros' : 'Más filtros' }}{{ moreCount ? ` (${moreCount})` : '' }}
				</NcButton>
			</div>
			<div v-if="more" class="territorio-analisis__filter-grid territorio-analisis__filter-grid--more">
				<NcTextField
					class="territorio-analisis__search"
					type="search"
					label="Buscar"
					placeholder="Nombre, dirección o contacto"
					:modelValue="filter.query"
					@update:modelValue="update('query', $event)" />
				<NcSelect
					v-for="key in ['kind', 'location']"
					:key="key"
					class="territorio-analisis__select"
					v-bind="pickerProps(key)"
					@update:modelValue="update(key, $event.id)" />
			</div>
			<div class="territorio-analisis__chips">
				<p
					class="territorio-analisis__result-count"
					role="status"
					aria-live="polite"
					aria-atomic="true">
					<strong>{{ summary.total }}</strong> de {{ inventory.assets.length }} lugares
				</p>
				<NcButton
					v-for="chip in chips"
					:key="chip.key"
					class="territorio-analisis__chip"
					alignment="center-reverse"
					:aria-label="`Quitar filtro ${chip.label}`"
					@click="update(chip.key, '')">
					<template #icon>
						<NcIconSvgWrapper :path="mdiClose" />
					</template>
					{{ chip.label }}
				</NcButton>
				<NcButton v-if="chips.length" variant="tertiary" @click="clear">
					Limpiar
				</NcButton>
			</div>
		</form>

		<section class="territorio-analisis__chart" aria-labelledby="analysis-sectors">
			<h3 id="analysis-sectors">
				Sectores
			</h3>
			<p v-if="!comparison.sectors.length" class="territorio-analisis__muted">
				Sin sectores.
			</p>
			<table v-else class="territorio-analisis__sectors" aria-labelledby="analysis-sectors">
				<thead>
					<tr>
						<th scope="col">
							Sector
						</th>
						<th scope="col" class="territorio-analisis__number">
							Personas inscritas
						</th>
						<th scope="col" class="territorio-analisis__number">
							Lugares
						</th>
						<th scope="col">
							Lugares por cada 1.000 personas
						</th>
					</tr>
				</thead>
				<tbody>
					<!-- The button carries the row for the keyboard; its click reaches the <tr>. -->
					<tr
						v-for="sector in comparison.sectors"
						:key="sector.id"
						:class="{ 'territorio-analisis__sector--chosen': isChosen(sector) }"
						@click="update('areaId', isChosen(sector) ? '' : String(sector.id))">
						<th scope="row">
							<NcButton
								class="territorio-analisis__sector"
								variant="tertiary-no-background"
								alignment="start"
								wide
								:aria-pressed="isChosen(sector)">
								<span class="territorio-analisis__sector-body"><span class="territorio-analisis__swatch" aria-hidden="true" :style="{ background: sector.colour }" />{{ sector.label }}</span>
							</NcButton>
						</th>
						<td class="territorio-analisis__number">
							{{ numberText(sector.people) }}
							<NcButton
								v-if="sector.people === null"
								class="territorio-analisis__add"
								variant="tertiary"
								:aria-label="`Agregar la población inscrita de ${sector.label}`"
								@click.stop="$emit('editSector', sector.id)">
								Agregar
							</NcButton>
						</td>
						<td class="territorio-analisis__number">
							{{ numberText(sector.places) }}
						</td>
						<td>
							<span class="territorio-analisis__rate">
								<span v-if="sector.rate !== null" class="territorio-analisis__track" aria-hidden="true"><span :style="{ width: width(sector.rate, rateMax) }" /></span>
								<strong>{{ numberText(sector.rate, 1) }}</strong>
							</span>
						</td>
					</tr>
				</tbody>
				<tfoot>
					<tr>
						<th scope="row">
							Todos los sectores
						</th>
						<td class="territorio-analisis__number">
							{{ numberText(comparison.total.people) }}
						</td>
						<td class="territorio-analisis__number">
							{{ numberText(comparison.total.places) }}
						</td>
						<td>
							<span class="territorio-analisis__rate"><strong>{{ numberText(comparison.total.rate, 1) }}</strong></span>
						</td>
					</tr>
				</tfoot>
			</table>
		</section>

		<div class="territorio-analisis__charts">
			<section class="territorio-analisis__chart" aria-labelledby="analysis-categories">
				<h3 id="analysis-categories">
					{{ category ? 'Subcategorías' : 'Categorías' }}
				</h3>
				<p v-if="summary.total === 0" class="territorio-analisis__muted">
					{{ inventory.assets.length ? 'Nada coincide.' : 'Todavía no hay lugares.' }}
				</p>
				<template v-else>
					<NcButton
						v-for="bar in bars"
						:key="bar.id"
						class="territorio-analisis__bar"
						variant="tertiary"
						alignment="start"
						wide
						:pressed="bar.id === categoryPicked"
						:aria-label="`${bar.label}: ${bar.total}`"
						@click="update('categoryId', bar.id === categoryPicked ? filter.categoryId : bar.id)">
						<span class="territorio-analisis__bar-body">
							<span class="territorio-analisis__bar-label">{{ bar.label }}</span>
							<span class="territorio-analisis__track" aria-hidden="true"><span :style="{ width: width(bar.total, barMax), background: bar.color }" /></span>
							<strong>{{ bar.total }}</strong>
						</span>
					</NcButton>
					<p v-if="summary.unclassified" class="territorio-analisis__muted">
						{{ summary.unclassified }} sin clasificación reconocible.
					</p>
				</template>
			</section>
			<section class="territorio-analisis__chart territorio-analisis__review" aria-labelledby="analysis-review">
				<h3 id="analysis-review">
					Por revisar
				</h3>
				<NcButton
					v-for="choice in toReview"
					:key="choice.id"
					class="territorio-analisis__metric"
					variant="tertiary"
					alignment="start"
					wide
					:pressed="filter.location === choice.id"
					@click="review(choice.id)">
					<span class="territorio-analisis__metric-body"><strong>{{ choice.total }}</strong> <span class="territorio-analisis__metric-label">{{ choice.label }}</span></span>
				</NcButton>
			</section>
		</div>
	</div>
</template>

<script>
import { mdiClose, mdiFilterVariant } from '@mdi/js'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import NcSelect from '@nextcloud/vue/components/NcSelect'
import NcTextField from '@nextcloud/vue/components/NcTextField'
import MenuButton from './MenuButton.vue'
import { ANALYSIS_KINDS, analysisChips, analysisLocations, emptyAnalysisFilter, placesToReview, sectorComparison } from '../analytics.js'
import { numberText } from '../measure.js'

/**
 * NcSelect options in what a filter stores: each choice's id as a String ('' is «all»).
 *
 * @param {Array<object>} choices the choices, each with an id
 * @param {(choice: object) => string} label the text a choice shows
 * @return {Array<object>} one option per choice
 */
function options(choices, label = (choice) => choice.label) {
	return choices.map((choice) => ({ id: String(choice.id), label: label(choice) }))
}

/**
 * NcSelect has no option groups: each group's name is a row of its own that cannot be picked.
 *
 * @param {Array<object>} groups the groups, each with an id and a label
 * @param {(group: object) => Array<object>} rows the options of a group
 * @return {Array<object>} each group's name row, then its options
 */
function grouped(groups, rows) {
	return groups.flatMap((group) => [{ id: `group-${group.id}`, label: group.label, group: true }, ...rows(group)])
}

export default {
	name: 'AnalysisView',
	components: { MenuButton, NcButton, NcIconSvgWrapper, NcSelect, NcTextField },
	props: {
		inventory: { type: Object, required: true },
		summary: { type: Object, required: true },
		filter: { type: Object, required: true },
	},

	emits: ['update:filter', 'showMap', 'showTabla', 'editSector'],

	setup() {
		return { mdiClose, mdiFilterVariant, numberText }
	},

	data() {
		return { more: false }
	},

	computed: {
		comparison() { return sectorComparison(this.inventory, this.filter) },
		chips() { return analysisChips(this.inventory, this.filter) },
		moreCount() { return this.chips.filter((chip) => ['query', 'kind', 'location'].includes(chip.key)).length },
		toReview() { return placesToReview(this.inventory, this.filter) },

		// One group per Subcategory, so a Sector and a Unidad Vecinal of the same name stay apart.
		zoneGroups() {
			const groups = new Map()
			for (const zone of this.inventory.zones) {
				groups.set(zone.subcategoryId, [...(groups.get(zone.subcategoryId) ?? []), zone])
			}
			return [...groups].map(([id, zones]) => ({ id, label: this.inventory.subcategories.get(id)?.label ?? '', zones }))
		},

		// «Categoría» holds both levels: a Category's option is its id, a Subcategory's «Category id/its own».
		categoryPicked() { return [this.filter.categoryId, this.filter.subcategoryId].filter(Boolean).join('/') },
		category() { return this.summary.categories.find((category) => String(category.id) === String(this.filter.categoryId)) },
		bars() {
			return this.category?.subcategories.map((subcategory) => ({ ...subcategory, id: `${this.category.id}/${subcategory.id}`, color: this.category.color }))
				?? this.summary.categories.map((category) => ({ ...category, id: String(category.id) }))
		},

		pickers() {
			const all = (label) => ({ id: '', label })
			return {
				areaId: { inputLabel: 'Dentro de', options: [all('Todo el territorio'), ...grouped(this.zoneGroups, (group) => options(group.zones, (zone) => zone.name))] },
				categoryId: {
					inputLabel: 'Categoría',
					options: [all('Todas'), ...this.inventory.categories.flatMap((category) => [
						...options([category]),
						...category.subcategories.map((subcategory) => ({ id: `${category.id}/${subcategory.id}`, label: `\u00a0\u00a0\u00a0${subcategory.label}` })),
					])],
				},

				kind: { inputLabel: 'Tipo', options: [all('Todos'), ...options(ANALYSIS_KINDS)] },
				location: { inputLabel: 'Ubicación', options: [all('Todas'), ...options(analysisLocations(this.inventory))] },
			}
		},

		barMax() { return Math.max(1, ...this.bars.map((bar) => bar.total)) },
		rateMax() { return Math.max(...this.comparison.sectors.map((sector) => sector.rate)) || 1 },
	},

	methods: {
		pickerProps(key) {
			const picker = this.pickers[key]
			const id = key === 'categoryId' ? this.categoryPicked : String(this.filter[key])
			return {
				...picker,
				// What is chosen can leave the list while it is chosen: its Zone retired, the last Sector gone.
				modelValue: picker.options.find((option) => option.id === id) ?? { id, label: 'No disponible' },
				selectable: (option) => !option.group,
				clearable: false,
			}
		},

		update(key, value) {
			const filter = { ...this.filter, [key]: value }
			if (key === 'categoryId') {
				[filter.categoryId, filter.subcategoryId = ''] = value.split('/')
			}
			this.$emit('update:filter', filter)
		},

		review(location) {
			this.more = true
			this.update('location', this.filter.location === location ? '' : location)
		},

		isChosen(sector) { return String(this.filter.areaId) === String(sector.id) },
		clear() { this.$emit('update:filter', emptyAnalysisFilter()) },
		width(total, max) { return `${total / max * 100}%` },
	},
}
</script>

<style scoped>
.territorio-analisis {
	box-sizing: border-box;
	height: 100%;
	overflow-y: auto;
	padding: 24px clamp(16px, 3vw, 48px) 40px;
	background: var(--color-main-background);
	color: var(--color-main-text);
}
.territorio-analisis__header { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 20px; }
.territorio-analisis h2 { font-size: calc(var(--default-font-size) * 1.75); font-weight: 700; margin: 0 auto 0 0; }
.territorio-analisis h3 { font-size: calc(var(--default-font-size) * 1.2); font-weight: 600; margin: 0 0 8px; }
.territorio-analisis p { line-height: 1.5; }
.territorio-analisis__muted { color: var(--color-text-maxcontrast); }
.territorio-analisis__actions { display: flex; gap: 8px; flex-wrap: wrap; }
.territorio-analisis__filters { display: grid; gap: 12px; margin-bottom: 20px; }
.territorio-analisis__filter-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(220px, 100%), 1fr)); gap: 12px; align-items: end; }
.territorio-analisis .territorio-analisis__select { width: 100%; min-width: 0; margin: 0; }
.territorio-analisis__chips { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; min-height: 44px; }
.territorio-analisis__result-count { margin: 0; }
/* A bar, a Sector and a row of «Por revisar» lay their parts out over the whole button, on as many lines as
   they need; NcButton draws its text on one line. */
.territorio-analisis__charts .territorio-analisis__metric, .territorio-analisis__chart .territorio-analisis__bar { min-height: 44px; padding-block: 8px; }
.territorio-analisis__metric :deep(.button-vue__text), .territorio-analisis__bar :deep(.button-vue__text), .territorio-analisis__sector :deep(.button-vue__text) { flex: 1 1 auto; white-space: normal; text-align: start; }
.territorio-analisis__metric-body { display: flex; align-items: center; gap: 12px; }
.territorio-analisis__metric strong { min-width: 1.5em; font-size: calc(var(--default-font-size) * 1.4); font-variant-numeric: tabular-nums; }
.territorio-analisis__metric-label { text-decoration: underline; }
.territorio-analisis__charts { display: flex; flex-wrap: wrap; gap: 20px; margin-top: 20px; }
.territorio-analisis__charts > .territorio-analisis__chart { flex: 999 1 min(420px, 100%); box-sizing: border-box; }
.territorio-analisis__charts > .territorio-analisis__review { flex: 1 1 270px; }
.territorio-analisis__chart { border: 1px solid var(--color-border); border-radius: 12px; padding: 20px; min-width: 0; }
.territorio-analisis__bar-body { display: grid; grid-template-columns: minmax(0, 13em) 1fr 3em; align-items: center; gap: 12px; }
.territorio-analisis__bar-label { overflow-wrap: anywhere; }
.territorio-analisis__bar strong { text-align: end; font-variant-numeric: tabular-nums; }
.territorio-analisis__track { display: block; height: 12px; background: var(--color-background-dark); border-radius: 4px; overflow: hidden; }
.territorio-analisis__track > span { display: block; height: 100%; border-radius: inherit; background: var(--color-primary-element); }
/* Nextcloud keeps a table's text on one line and gives its cells the arrow cursor. */
.territorio-analisis__sectors { width: 100%; border-collapse: collapse; font-size: var(--default-font-size); white-space: normal; }
.territorio-analisis__sectors th, .territorio-analisis__sectors td { padding: 4px 8px; border-bottom: 1px solid var(--color-border); text-align: start; }
.territorio-analisis__sectors thead th { color: var(--color-text-maxcontrast); font-size: var(--font-size-small); font-weight: 600; }
.territorio-analisis__sectors tbody :is(th, td) { cursor: pointer; }
.territorio-analisis__sectors tbody tr:hover { background: var(--color-background-hover); }
.territorio-analisis__sectors tbody tr.territorio-analisis__sector--chosen { background: var(--color-primary-element-light); }
.territorio-analisis__sectors tfoot th, .territorio-analisis__sectors tfoot td { padding-block: 12px; border-top: 2px solid var(--color-main-text); border-bottom: none; font-weight: 700; }
.territorio-analisis__sectors .territorio-analisis__number { text-align: end; font-variant-numeric: tabular-nums; }
.territorio-analisis__sectors .button-vue { padding-inline: 0; }
.territorio-analisis__sector-body { display: flex; min-width: 7em; align-items: center; gap: 8px; font-weight: 600; overflow-wrap: anywhere; }
.territorio-analisis__swatch { flex: none; width: 14px; height: 14px; border-radius: 4px; }
.territorio-analisis__number .territorio-analisis__add { display: inline-flex; margin-inline-start: 8px; vertical-align: middle; }
.territorio-analisis__rate { display: flex; align-items: center; justify-content: flex-end; gap: 12px; font-variant-numeric: tabular-nums; }
.territorio-analisis__rate .territorio-analisis__track { flex: 1; }
@media (max-width: 700px) {
	.territorio-analisis__bar-body { grid-template-columns: 1fr 1fr 2em; }
	.territorio-analisis__chart { padding: 14px; }
	.territorio-analisis__sectors { width: calc(100% + 16px); margin-inline: -8px; }
	.territorio-analisis__sectors th, .territorio-analisis__sectors td { padding-inline: 4px; }
	.territorio-analisis__sector-body { min-width: 5em; }
	.territorio-analisis__rate { flex-wrap: wrap; gap: 4px; }
	.territorio-analisis__rate .territorio-analisis__track { flex-basis: 100%; }
}
</style>
