<template>
	<div class="territorio-tabla" data-testid="tabla">
		<div class="territorio-tabla__head">
			<MenuButton />
			<h2>Tabla</h2>

			<div class="territorio-tabla__filters">
				<NcTextField
					class="territorio-tabla__search"
					type="search"
					label="Buscar en la tabla"
					placeholder="Nombre, dirección o contacto"
					:modelValue="view.query"
					@update:modelValue="$emit('update:view', { ...view, query: $event })" />
				<NcSelect
					v-if="sectorOptions.length > 0"
					inputLabel="Sector"
					:options="sectorOptions"
					:modelValue="view.sectorId"
					:reduce="(option) => option.id"
					:clearable="false"
					@update:modelValue="$emit('update:view', { ...view, sectorId: $event })" />
				<NcButton
					v-if="selection !== null"
					aria-label="Quitar Resultados de Análisis"
					@click="$emit('update:view', { ...view, analysisFilter: null })">
					<template #icon>
						<NcIconSvgWrapper :path="mdiClose" />
					</template>
					Resultados de Análisis
				</NcButton>
			</div>

			<!--
				Which columns to draw, as one checkbox each — folded behind a native
				<details> whose summary counts what is on, so eleven checkboxes stop
				being the first thing the pane shows. No configuration modal and no
				reordering (#105, out of scope): the whole control is still this one
				inline disclosure, where a person can see what it does to the table
				under it.
			-->
			<details class="territorio-tabla__columns-details">
				<summary class="territorio-tabla__columns-toggle">
					Columnas
					<span class="territorio-tabla__columns-count">
						{{ shown.length }}/{{ COLUMNS.length }}
					</span>
				</summary>
				<div class="territorio-tabla__columns">
					<NcCheckboxRadioSwitch
						v-for="column in COLUMNS"
						:key="column.key"
						type="checkbox"
						:modelValue="!view.hidden.has(column.key)"
						@update:modelValue="toggleColumn(column.key)">
						{{ column.label }}
					</NcCheckboxRadioSwitch>
				</div>
			</details>

			<p class="territorio-tabla__count" role="status">
				{{ rows.length }} {{ rows.length === 1 ? 'registro' : 'registros' }}{{ narrowed ? ` de ${features.length}` : '' }}
			</p>
		</div>

		<!--
			Two empty states, not one:
			"nothing matched" is a different fact from "there is nothing here", and
			showing the second when the first is true reads as data loss.
		-->
		<NcEmptyContent
			v-if="rows.length === 0"
			:name="narrowed ? 'Nada coincide.' : 'Todavía no hay registros'">
			<template #icon>
				<svg
					viewBox="0 0 24 24"
					width="64"
					height="64"
					aria-hidden="true">
					<path fill="currentColor" d="M3 5h18v2H3V5Zm0 6h18v2H3v-2Zm0 6h18v2H3v-2Z" />
				</svg>
			</template>
			<template v-if="narrowed" #action>
				<NcButton @click="$emit('update:view', { ...view, query: '', sectorId: '', analysisFilter: null })">
					Ver todos
				</NcButton>
			</template>
		</NcEmptyContent>

		<!--
			A native <table>: @nextcloud/vue ships no table component, and the
			browser already draws rows, columns and a header that a screen reader
			announces as one. `aria-sort` on the header cell is how the sort is
			announced — it is the platform's own attribute for exactly this.

			Drawn only while a column is on: unticking all eleven would otherwise
			leave a header with no cells and one blank row per record — `rows.length` is
			still what it was, so the empty state above does not catch it. The
			checkbox row stays, which is the way back.
		-->
		<table v-else-if="shown.length > 0" class="territorio-tabla__table" data-testid="tabla-table">
			<thead>
				<tr>
					<th
						v-for="column in shown"
						:key="column.key"
						:data-key="column.key"
						scope="col"
						:class="{ 'territorio-tabla__cell--first': column.key === shown[0].key }"
						:aria-sort="sortedBy(column.key)">
						<!--
							A button, not a click handler on the <th>: a header that can
							only be reached with a mouse is a sort half the people using
							this app cannot perform, and the browser gives a button its
							focus ring, its Enter and its Space for nothing.
						-->
						<NcButton
							class="territorio-tabla__sort"
							variant="tertiary-no-background"
							alignment="start"
							size="small"
							wide
							@click="sortBy(column.key)">
							{{ column.label }}
							<span class="territorio-tabla__arrow" aria-hidden="true">{{ arrow(column.key) }}</span>
						</NcButton>
					</th>
				</tr>
			</thead>
			<tbody>
				<tr
					v-for="row in rows"
					:key="row.id"
					:class="{ 'territorio-tabla__row--selected': row.id === selectedId }"
					@click="$emit('select', row.id)">
					<!-- The first SHOWN cell carries the button, so the row opens from the
					     keyboard even when «Nombre» is hidden; the click on the <tr> stays. -->
					<td
						v-for="column in shown"
						:key="column.key"
						:data-key="column.key"
						:title="row.cells[column.key] || null"
						:class="{ 'territorio-tabla__cell--first': column.key === shown[0].key }">
						<NcButton
							v-if="column.key === shown[0].key"
							class="territorio-tabla__open"
							variant="tertiary-no-background"
							alignment="start"
							size="small"
							:aria-label="`Abrir registro «${row.cells[column.key]}»`">
							{{ row.cells[column.key] }}
						</NcButton>
						<template v-else>
							{{ row.cells[column.key] }}
						</template>
					</td>
				</tr>
			</tbody>
		</table>
	</div>
</template>

<script>
import { mdiClose } from '@mdi/js'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcCheckboxRadioSwitch from '@nextcloud/vue/components/NcCheckboxRadioSwitch'
import NcEmptyContent from '@nextcloud/vue/components/NcEmptyContent'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import NcSelect from '@nextcloud/vue/components/NcSelect'
import NcTextField from '@nextcloud/vue/components/NcTextField'
import MenuButton from './MenuButton.vue'
import { COLUMNS, narrow, rowsFor, sortRows } from '../tabla.js'
import { indexSubcategories, sectorOptions } from '../taxonomy.js'

export default {
	name: 'TablaView',

	components: { MenuButton, NcButton, NcCheckboxRadioSwitch, NcEmptyContent, NcIconSvgWrapper, NcSelect, NcTextField },

	props: {
		features: { type: Array, required: true },
		// The Features brought from Análisis, or null for none.
		selection: { type: Array, default: null },
		taxonomy: { type: Array, required: true },
		divisions: { type: Array, default: () => [] },
		selectedId: { type: Number, default: null },
		view: { type: Object, required: true },
	},

	emits: ['select', 'update:view'],

	data() {
		return { COLUMNS, mdiClose }
	},

	computed: {
		shown() {
			return COLUMNS.filter((column) => !this.view.hidden.has(column.key))
		},

		subcategories() {
			return indexSubcategories(this.taxonomy)
		},

		sectorOptions() {
			return sectorOptions(this.taxonomy, this.divisions)
		},

		narrowed() {
			return this.selection !== null || this.view.query.trim() !== '' || this.view.sectorId !== ''
		},

		rows() {
			return sortRows(
				rowsFor(narrow(this.selection ?? this.features, this.view, this.subcategories), this.subcategories, this.divisions),
				this.view.key,
				this.view.ascending,
			)
		},
	},

	methods: {
		sortBy(key) {
			this.$emit('update:view', {
				...this.view,
				key,
				ascending: this.view.key === key ? !this.view.ascending : true,
			})
		},

		toggleColumn(key) {
			const hidden = new Set(this.view.hidden)
			if (hidden.has(key)) {
				hidden.delete(key)
			} else {
				hidden.add(key)
			}

			this.$emit('update:view', { ...this.view, hidden })
		},

		sortedBy(key) {
			if (this.view.key !== key) {
				return 'none'
			}

			return this.view.ascending ? 'ascending' : 'descending'
		},

		arrow(key) {
			if (this.view.key !== key) {
				return ''
			}

			return this.view.ascending ? '▲' : '▼'
		},
	},
}
</script>

<style scoped>
.territorio-tabla {
	padding: 16px 24px 32px;
	overflow: auto;
	height: 100%;
	background: var(--color-main-background);
}

.territorio-tabla__head h2 {
	font-size: 1.3em;
	margin-bottom: 12px;
	color: var(--color-main-text);
}

.territorio-tabla__filters {
	display: flex;
	flex-wrap: wrap;
	align-items: flex-end;
	gap: 12px;
	margin-bottom: 12px;
}

.territorio-tabla__search {
	flex: 1 1 260px;
	max-width: 420px;
}

/* NcSelect's own margin would lift it off the search box's line. */
.territorio-tabla__filters :deep(.v-select) {
	margin-bottom: 0;
}

.territorio-tabla__count {
	font-size: var(--default-font-size);
	font-weight: 600;
	margin-bottom: 12px;
	color: var(--color-main-text);
}

.territorio-tabla__columns-details {
	margin-bottom: 16px;
	padding-bottom: 8px;
	border-bottom: 1px solid var(--color-border);
}

.territorio-tabla__columns-toggle {
	cursor: pointer;
	font-weight: 600;
	font-size: var(--font-size-small);
	color: var(--color-text-maxcontrast);
}

.territorio-tabla__columns-count {
	color: var(--color-text-maxcontrast);
	font-weight: normal;
	font-size: 0.85em;
	margin-inline-start: 6px;
}

.territorio-tabla__columns {
	display: flex;
	flex-wrap: wrap;
	gap: 8px 16px;
	margin-top: 8px;
}

.territorio-tabla__table {
	border-collapse: collapse;
	width: 100%;
	font-size: var(--default-font-size);
}

.territorio-tabla__table th {
	position: sticky;
	top: 0;
	z-index: 1;
	background: var(--color-main-background);
	text-align: start;
	white-space: nowrap;
	border-bottom: 2px solid var(--color-border-dark);
	color: var(--color-text-maxcontrast);
}

.territorio-tabla__table td {
	padding: 8px 10px;
	border-bottom: 1px solid var(--color-border);
	max-width: 22em;
	overflow: hidden;
	text-overflow: ellipsis;
	white-space: nowrap;
	color: var(--color-main-text);
}

.territorio-tabla__cell--first {
	position: sticky;
	left: 0;
	background: var(--color-main-background);
}

.territorio-tabla__table th.territorio-tabla__cell--first {
	z-index: 2;
}

.territorio-tabla__table tbody tr:hover .territorio-tabla__cell--first {
	background: var(--color-background-hover);
}

.territorio-tabla__row--selected .territorio-tabla__cell--first {
	background: var(--color-primary-element-light);
}

.territorio-tabla__table tbody tr:hover {
	background: var(--color-background-hover);
	cursor: pointer;
}

.territorio-tabla__row--selected {
	background: var(--color-primary-element-light);
}

/* The record's name, in the theme's primary colour: it is the way into the record. */
.territorio-tabla__open {
	color: var(--color-primary-element);
}
</style>
