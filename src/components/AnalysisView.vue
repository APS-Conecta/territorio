<template>
	<div class="territorio-analisis">
		<header class="territorio-analisis__header">
			<MenuButton />
			<div>
				<p class="territorio-analisis__eyebrow">
					Inventario del centro
				</p>
				<h2>Activos comunitarios</h2>
				<p class="territorio-analisis__muted">
					Explore los activos registrados. Los filtros del mapa no cambian este análisis.
				</p>
			</div>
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
				<label class="territorio-analisis__search">
					<span>Buscar activos</span>
					<input
						type="search"
						:value="filter.query"
						placeholder="Nombre, dirección o contacto"
						@input="update('query', $event.target.value)">
				</label>
				<NcSelect
					v-for="key in ['areaId', 'categoryId']"
					:key="key"
					class="territorio-analisis__select"
					v-bind="pickerProps(key)"
					@update:modelValue="update(key, $event)" />
			</div>
			<details class="territorio-analisis__more">
				<summary>Más filtros<span v-if="advancedCount"> ({{ advancedCount }} activos)</span></summary>
				<div class="territorio-analisis__filter-grid territorio-analisis__filter-grid--more">
					<NcSelect
						v-for="key in ['subcategoryId', 'kind', 'location']"
						:key="key"
						class="territorio-analisis__select"
						v-bind="pickerProps(key)"
						@update:modelValue="update(key, $event)" />
				</div>
			</details>
			<div v-if="chips.length" class="territorio-analisis__chips" aria-label="Filtros aplicados">
				<NcButton
					v-for="chip in chips"
					:key="chip.key"
					class="territorio-analisis__chip"
					:aria-label="`Quitar ${chip.label}`"
					@click="update(chip.key, '')">
					<template #icon>
						<NcIconSvgWrapper :path="mdiClose" />
					</template>
					{{ chip.label }}
				</NcButton>
				<NcButton variant="tertiary" @click="clear">
					Limpiar filtros
				</NcButton>
			</div>
		</form>

		<p
			class="territorio-analisis__result-count"
			role="status"
			aria-live="polite"
			aria-atomic="true">
			<strong>{{ summary.total }}</strong> de {{ inventory.assets.length }} activos registrados
			<span v-if="chips.length" class="territorio-analisis__muted"> · con los filtros aplicados</span>
		</p>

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

		<div class="territorio-analisis__metrics">
			<NcButton
				class="territorio-analisis__metric"
				alignment="start"
				wide
				:pressed="filter.location === 'located'"
				@click="update('location', 'located')">
				<span class="territorio-analisis__metric-body"><span>Con ubicación</span><strong>{{ summary.locations.located }}</strong><small>Ver activos ubicados</small></span>
			</NcButton>
			<NcButton
				class="territorio-analisis__metric"
				alignment="start"
				wide
				:pressed="filter.location === 'missing'"
				@click="update('location', 'missing')">
				<span class="territorio-analisis__metric-body"><span>Sin ubicación</span><strong>{{ summary.locations.missing }}</strong><small>Revisar registros</small></span>
			</NcButton>
			<NcButton
				class="territorio-analisis__metric"
				alignment="start"
				wide
				:pressed="filter.location === 'outside'"
				@click="update('location', 'outside')">
				<span class="territorio-analisis__metric-body"><span>Fuera de sectores conocidos</span><strong>{{ summary.locations.outside }}</strong><small>Con ubicación, fuera de sus límites</small></span>
			</NcButton>
		</div>
		<p v-if="summary.locations.unassessed" class="territorio-analisis__muted">
			{{ summary.locations.unassessed }} activos tienen ubicación, pero no hay límites de sectores para compararlos.
		</p>

		<div v-if="summary.total === 0" class="territorio-analisis__empty">
			<h3>{{ inventory.assets.length ? 'Ningún activo coincide' : 'Todavía no hay activos registrados' }}</h3>
			<p>{{ inventory.assets.length ? 'Cambia o limpia los filtros para ampliar los resultados.' : 'Agrega activos desde el mapa o importa la planilla del centro.' }}</p>
			<NcButton v-if="chips.length" variant="tertiary" @click="clear">
				Limpiar filtros
			</NcButton>
		</div>
		<div v-else class="territorio-analisis__charts">
			<section class="territorio-analisis__chart" aria-labelledby="analysis-categories">
				<h3 id="analysis-categories">
					Por categoría
				</h3>
				<p class="territorio-analisis__muted">
					Selecciona una barra para filtrar.
				</p>
				<div v-for="category in shownCategories" :key="category.id" class="territorio-analisis__category">
					<NcButton
						class="territorio-analisis__bar"
						variant="tertiary"
						alignment="start"
						wide
						:pressed="String(filter.categoryId) === String(category.id)"
						:aria-label="`${category.label}: ${category.total} activos. Filtrar categoría`"
						@click="update('categoryId', String(category.id))">
						<span class="territorio-analisis__bar-body">
							<span class="territorio-analisis__bar-label">{{ category.label }}</span>
							<strong>{{ category.total }}</strong>
							<span class="territorio-analisis__track" aria-hidden="true"><span :style="{ width: width(category.total, categoryMax), background: category.color }" /></span>
						</span>
					</NcButton>
					<details v-if="category.subcategories.filter(subcategory => subcategory.total > 0).length">
						<summary>Ver subcategorías</summary>
						<NcButton
							v-for="subcategory in category.subcategories.filter(subcategory => subcategory.total > 0)"
							:key="subcategory.id"
							class="territorio-analisis__subcategory"
							variant="tertiary"
							alignment="start"
							wide
							:pressed="String(filter.subcategoryId) === String(subcategory.id)"
							@click="selectSubcategory(category.id, subcategory.id)">
							<span class="territorio-analisis__subcategory-body"><span>{{ subcategory.label }}</span><strong>{{ subcategory.total }}</strong></span>
						</NcButton>
					</details>
				</div>
				<p v-if="summary.unclassified" class="territorio-analisis__muted">
					{{ summary.unclassified }} activos sin clasificación reconocible.
				</p>
			</section>
		</div>
	</div>
</template>

<script>
import { mdiClose } from '@mdi/js'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import NcSelect from '@nextcloud/vue/components/NcSelect'
import MenuButton from './MenuButton.vue'
import { ANALYSIS_KINDS, ANALYSIS_LOCATIONS, analysisChips, emptyAnalysisFilter, sectorComparison } from '../analytics.js'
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
	components: { MenuButton, NcButton, NcIconSvgWrapper, NcSelect },
	props: {
		inventory: { type: Object, required: true },
		summary: { type: Object, required: true },
		filter: { type: Object, required: true },
	},

	emits: ['update:filter', 'showMap', 'showTabla', 'editSector'],

	setup() {
		return { mdiClose, numberText }
	},

	computed: {
		comparison() { return sectorComparison(this.inventory, this.filter) },
		chips() { return analysisChips(this.inventory, this.filter) },
		advancedCount() { return this.chips.filter((chip) => !['query', 'categoryId', 'areaId'].includes(chip.key)).length },

		// One group per Subcategory, so a Sector and a Unidad Vecinal of the same name stay apart.
		zoneGroups() {
			const groups = new Map()
			for (const zone of this.inventory.zones) {
				groups.set(zone.subcategoryId, [...(groups.get(zone.subcategoryId) ?? []), zone])
			}
			return [...groups].map(([id, zones]) => ({ id, label: this.inventory.subcategories.get(id)?.label ?? '', zones }))
		},

		subcategoryGroups() {
			return this.inventory.categories.filter((category) => !this.filter.categoryId || String(category.id) === String(this.filter.categoryId))
		},

		pickers() {
			const all = (label) => ({ id: '', label })
			return {
				areaId: { inputLabel: 'Dentro de', options: [all('Todo el territorio'), ...grouped(this.zoneGroups, (group) => options(group.zones, (zone) => zone.name))] },
				categoryId: { inputLabel: 'Categoría', options: [all('Todas las categorías'), ...options(this.inventory.categories)] },
				subcategoryId: { inputLabel: 'Subcategoría', options: [all('Todas las subcategorías'), ...grouped(this.subcategoryGroups, (category) => options(category.subcategories))] },
				kind: { inputLabel: 'Tipo de activo', options: [all('Todos los tipos'), ...options(ANALYSIS_KINDS)] },
				location: { inputLabel: 'Ubicación', options: [all('Todas las ubicaciones'), ...options(ANALYSIS_LOCATIONS)] },
			}
		},

		shownCategories() { return this.summary.categories.filter((category) => category.total > 0) },
		categoryMax() { return Math.max(1, ...this.summary.categories.map((category) => category.total)) },
		rateMax() { return Math.max(...this.comparison.sectors.map((sector) => sector.rate)) || 1 },
	},

	methods: {
		pickerProps(key) {
			return {
				...this.pickers[key],
				modelValue: String(this.filter[key] ?? ''),
				reduce: (option) => option.id,
				selectable: (option) => !option.group,
				clearable: false,
			}
		},

		update(key, value) {
			const filter = { ...this.filter, [key]: value }
			if (key === 'categoryId') {
				filter.subcategoryId = ''
			}
			this.$emit('update:filter', filter)
		},

		selectSubcategory(categoryId, subcategoryId) {
			this.$emit('update:filter', { ...this.filter, categoryId: String(categoryId), subcategoryId: String(subcategoryId) })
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
.territorio-analisis__header { display: flex; justify-content: space-between; align-items: start; gap: 20px; flex-wrap: wrap; margin-bottom: 24px; }
.territorio-analisis__eyebrow { font-size: var(--font-size-small); font-weight: 600; color: var(--color-text-maxcontrast); margin: 0 0 4px; }
.territorio-analisis h2 { font-size: calc(var(--default-font-size) * 1.75); font-weight: 700; margin: 0 0 6px; }
.territorio-analisis h3 { font-size: calc(var(--default-font-size) * 1.2); font-weight: 600; margin: 0 0 8px; }
.territorio-analisis p { line-height: 1.5; }
.territorio-analisis__muted { color: var(--color-text-maxcontrast); }
.territorio-analisis__actions { display: flex; gap: 8px; flex-wrap: wrap; }
.territorio-analisis summary:focus-visible { outline: 2px solid var(--color-primary-element); outline-offset: 3px; }
.territorio-analisis__filters { padding: 16px; border: 1px solid var(--color-border); border-radius: 12px; }
.territorio-analisis__filter-grid { display: grid; grid-template-columns: 2fr 1fr 1fr; gap: 12px; }
.territorio-analisis__filter-grid--more { grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); margin-top: 12px; }
.territorio-analisis .territorio-analisis__select { width: 100%; min-width: 0; }
.territorio-analisis label { display: flex; flex-direction: column; gap: 4px; min-width: 0; font-size: var(--font-size-small); font-weight: 600; }
.territorio-analisis input { box-sizing: border-box; width: 100%; min-width: 0; max-width: 100%; min-height: 44px; margin: 0; padding: 8px 10px; border: 1px solid var(--color-border); border-radius: 6px; color: var(--color-main-text); background: var(--color-main-background); font-size: var(--default-font-size); }
.territorio-analisis__more { margin-top: 8px; }
.territorio-analisis summary { cursor: pointer; padding: 10px 0; font-size: var(--font-size-small); font-weight: 600; }
.territorio-analisis__chips { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 12px; }
.territorio-analisis__result-count { margin: 24px 0 16px; font-size: var(--default-font-size); }
.territorio-analisis__result-count strong { font-size: calc(var(--default-font-size) * 1.6); }
.territorio-analisis__metrics { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin-top: 24px; }
/* A metric, a bar, a Sector and a Subcategory lay their parts out over the whole button, on as many lines as
   they need; NcButton draws its text on one line. */
.territorio-analisis__metrics .territorio-analisis__metric, .territorio-analisis__chart .territorio-analisis__bar { min-height: 44px; padding-block: 8px; }
.territorio-analisis__metric :deep(.button-vue__text), .territorio-analisis__bar :deep(.button-vue__text), .territorio-analisis__sector :deep(.button-vue__text), .territorio-analisis__subcategory :deep(.button-vue__text) { flex: 1 1 auto; white-space: normal; text-align: start; }
.territorio-analisis__metric-body { display: flex; flex-direction: column; align-items: start; gap: 4px; padding: 8px 4px; }
.territorio-analisis__metric strong { font-size: calc(var(--default-font-size) * 1.85); line-height: 1.25; font-variant-numeric: tabular-nums; }
.territorio-analisis__metric small { font-weight: normal; }
.territorio-analisis__charts { margin-top: 24px; }
.territorio-analisis__chart { border: 1px solid var(--color-border); border-radius: 12px; padding: 20px; min-width: 0; }
.territorio-analisis__chart > .territorio-analisis__muted { font-size: var(--font-size-small); margin-bottom: 16px; }
.territorio-analisis__category { margin-bottom: 12px; }
.territorio-analisis__chart .territorio-analisis__bar { margin-bottom: 6px; }
.territorio-analisis__bar-body { display: grid; grid-template-columns: 1fr auto; gap: 8px 12px; }
.territorio-analisis__bar-label { overflow-wrap: anywhere; }
.territorio-analisis__bar strong { font-variant-numeric: tabular-nums; }
.territorio-analisis__track { grid-column: 1 / -1; display: block; height: 8px; background: var(--color-background-dark); border-radius: 4px; overflow: hidden; }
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
.territorio-analisis__category details { padding-inline-start: 10px; }
.territorio-analisis__category .territorio-analisis__subcategory { font-size: var(--font-size-small); }
.territorio-analisis__subcategory-body { display: flex; justify-content: space-between; gap: 12px; }
.territorio-analisis__empty { text-align: center; padding: 40px 16px; }
@media (max-width: 700px) {
	.territorio-analisis__filter-grid { grid-template-columns: 1fr 1fr; }
	.territorio-analisis__search { grid-column: 1 / -1; }
	.territorio-analisis__metrics { grid-template-columns: 1fr; }
	.territorio-analisis__metric-body { display: grid; grid-template-columns: 1fr auto; }
	.territorio-analisis__metric strong { grid-column: 2; grid-row: 1 / 3; }
	.territorio-analisis__chart { padding: 14px; }
	.territorio-analisis__sectors { width: calc(100% + 16px); margin-inline: -8px; }
	.territorio-analisis__sectors th, .territorio-analisis__sectors td { padding-inline: 4px; }
	.territorio-analisis__sector-body { min-width: 5em; }
	.territorio-analisis__rate { flex-wrap: wrap; gap: 4px; }
	.territorio-analisis__rate .territorio-analisis__track { flex-basis: 100%; }
}
@media (max-width: 420px) {
	.territorio-analisis__filter-grid--more { grid-template-columns: 1fr; }
}
</style>
