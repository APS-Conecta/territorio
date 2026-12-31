<template>
	<div
		class="territorio-omnibox"
		:class="{ 'territorio-omnibox--active': isFocused || query.trim() !== '' }"
		@focusout="onFocusOut">
		<div class="territorio-omnibox__bar">
			<!-- What the parent puts before the search icon: ☰ on a phone (#324). -->
			<slot />
			<div class="territorio-omnibox__icon" aria-hidden="true">
				<svg
					width="20"
					height="20"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="2">
					<circle cx="11" cy="11" r="8" />
					<line
						x1="21"
						y1="21"
						x2="16.65"
						y2="16.65" />
				</svg>
			</div>

			<input
				ref="inputRef"
				v-model="query"
				type="search"
				class="territorio-omnibox__input"
				placeholder="Buscar lugares y calles"
				aria-label="Buscar lugares y calles"
				maxlength="200"
				role="combobox"
				:aria-expanded="showDropdown ? 'true' : 'false'"
				aria-autocomplete="list"
				:aria-controls="showDropdown ? listId : null"
				:aria-activedescendant="activeOptionId"
				@focus="onFocus"
				@click="onFocus"
				@keydown.down.prevent="navigateResults(1)"
				@keydown.up.prevent="navigateResults(-1)"
				@keydown.enter.prevent="openRow"
				@keydown.esc="clearQuery">

			<NcButton
				v-if="query.trim() !== ''"
				class="territorio-omnibox__clear"
				variant="tertiary"
				title="Limpiar búsqueda"
				aria-label="Limpiar búsqueda"
				@click="clearQuery">
				<template #icon>
					<NcIconSvgWrapper :path="mdiClose" />
				</template>
			</NcButton>
		</div>

		<!-- A press anywhere in the list leaves the focus in the box, so the list stays open. -->
		<div
			v-if="showDropdown"
			:id="listId"
			class="territorio-omnibox__dropdown"
			role="listbox"
			aria-label="Resultados de búsqueda"
			@mousedown.prevent>
			<div role="group" aria-label="En tu mapa" class="territorio-omnibox__own">
				<div class="territorio-omnibox__heading">
					En tu mapa
				</div>
				<div
					v-for="(result, index) in results"
					:id="`${listId}-option-${index}`"
					:key="result.id"
					role="option"
					class="territorio-omnibox__item"
					:class="{ 'territorio-omnibox__item--highlighted': activeIndex === index }"
					:aria-selected="activeIndex === index ? 'true' : 'false'"
					@mousedown.prevent="chooseResult(result)">
					<div class="territorio-omnibox__item-icon" aria-hidden="true">
						<NcIconSvgWrapper :path="mdiMapMarker" />
					</div>
					<div class="territorio-omnibox__item-info">
						<div class="territorio-omnibox__item-title">
							{{ result.name }}
						</div>
						<div class="territorio-omnibox__item-subtitle">
							<span class="territorio-omnibox__badge">{{ result.subcategoryLabel || result.categoryLabel }}</span>
							<span v-if="result.address" class="territorio-omnibox__addr"> · {{ result.address }}</span>
						</div>
					</div>
				</div>
				<div v-if="results.length === 0" class="territorio-omnibox__empty">
					Sin resultados.
				</div>
			</div>

			<div
				v-for="group in osmGroups"
				ref="osmGroups"
				:key="group.name"
				role="group"
				:aria-label="group.name"
				class="territorio-omnibox__osm">
				<div v-if="group.answer !== null" class="territorio-omnibox__heading">
					<a
						v-if="group.answer !== osmRegion"
						href="https://www.openstreetmap.org/copyright"
						target="_blank"
						rel="noopener noreferrer">© OpenStreetMap</a>
					<template v-else>
						{{ group.name }}
					</template>
				</div>
				<div
					v-for="(result, index) in group.answer?.rows"
					:id="`${listId}-option-${group.first + index}`"
					:key="index"
					role="option"
					class="territorio-omnibox__item"
					:class="{ 'territorio-omnibox__item--highlighted': activeIndex === group.first + index }"
					:aria-selected="activeIndex === group.first + index ? 'true' : 'false'"
					@click="chooseOsm(result)">
					<div class="territorio-omnibox__item-icon" aria-hidden="true">
						<NcIconSvgWrapper :path="result.street ? mdiRoadVariant : mdiMapMarkerOutline" />
					</div>
					<div class="territorio-omnibox__item-info">
						<div class="territorio-omnibox__item-title">
							{{ result.title }}
						</div>
						<div class="territorio-omnibox__item-subtitle">
							<span class="territorio-omnibox__badge">{{ result.kind }}</span>
							<span v-if="result.address" class="territorio-omnibox__addr"> · {{ result.address }}</span>
						</div>
					</div>
				</div>
				<div role="status">
					<Spinner v-if="group.answer?.state === 'waiting'" label="Buscando en OpenStreetMap…" />
					<div v-else-if="group.answer?.state === 'failed'" class="territorio-omnibox__empty">
						OpenStreetMap no respondió.
						<NcButton variant="tertiary" @click="askOsm(group.ask)">
							Reintentar
						</NcButton>
					</div>
					<div v-else-if="group.answer?.rows.length === 0" class="territorio-omnibox__empty">
						Sin resultados.
					</div>
				</div>
				<div
					v-if="osm === null"
					:id="`${listId}-option-${optionCount - 1}`"
					role="option"
					class="territorio-omnibox__ask"
					:class="{ 'territorio-omnibox__item--highlighted': activeIndex === optionCount - 1 }"
					:aria-selected="activeIndex === optionCount - 1 ? 'true' : 'false'"
					@click="askOsm('searchOsm')">
					<NcIconSvgWrapper :path="mdiMagnify" />
					<span class="territorio-omnibox__ask-text">Buscar «{{ query.trim() }}» en OpenStreetMap</span>
				</div>
			</div>
		</div>
	</div>
</template>

<script>
import { mdiClose, mdiMagnify, mdiMapMarker, mdiMapMarkerOutline, mdiRoadVariant } from '@mdi/js'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import { Spinner } from '../aps/spinner.js'
import { matchOmnibox } from '../assets.js'

export default {
	name: 'OmniboxControl',

	components: { NcButton, NcIconSvgWrapper, Spinner },

	props: {
		modelValue: {
			type: String,
			default: '',
		},

		assets: {
			type: Array,
			default: () => [],
		},

		subcategories: {
			type: Map,
			default: () => new Map(),
		},

		/** The streets and places found while typing, which what OpenStreetMap answers takes the place of. */
		places: {
			type: Array,
			default: () => [],
		},

		/** Whether the Place search has yet to answer for the text on screen: until then `places` are of the text before. */
		placesPending: {
			type: Boolean,
			default: false,
		},

		/** What asking OpenStreetMap came to: its `state` ('waiting', 'failed' or 'answered') and `rows`; null until asked. */
		osm: {
			type: Object,
			default: null,
		},

		/** The same for the rest of the region; null until asked, which is after `osm` is answered. */
		osmRegion: {
			type: Object,
			default: null,
		},

		/** Whether OpenStreetMap can be asked at all: no row of its own while the search is off. */
		canAskOsm: {
			type: Boolean,
			required: true,
		},
	},

	emits: ['update:modelValue', 'selectAsset', 'searchOsm', 'searchOsmRegion', 'selectOsm', 'clear'],

	setup() {
		return { mdiClose, mdiMagnify, mdiMapMarker, mdiMapMarkerOutline, mdiRoadVariant }
	},

	data() {
		return {
			isFocused: false,
			activeIndex: -1,
			/** Whether Enter was pressed before the answer, whose first row it opens. */
			enterWaits: false,
			/** The id of the listbox this combobox owns: what aria-controls names, and every option's id builds on. */
			listId: 'territorio-omnibox-list',
		}
	},

	computed: {
		query: {
			get() {
				return this.modelValue
			},

			set(val) {
				this.$emit('update:modelValue', val)
				this.activeIndex = -1
				this.enterWaits = false
				// Choosing a result drops `isFocused` while the input keeps the real
				// focus, so a second search typed without leaving the box would find
				// results and show none. Typing is the proof it is focused.
				this.isFocused = true
			},
		},

		results() {
			if (!this.query || this.query.trim() === '') {
				return []
			}
			return matchOmnibox(this.query, {
				assets: this.assets,
				subcategories: this.subcategories,
				limit: 10,
			})
		},

		showDropdown() {
			return this.isFocused && this.query.trim() !== ''
		},

		/** Whether the rows below the records have yet to come: OpenStreetMap's once asked, the Place search's before. */
		pending() {
			return this.osm === null ? this.placesPending : this.osm.state === 'waiting'
		},

		/** How many rows the arrows go through: the records, then OpenStreetMap's, then the one that asks it, until asked. */
		optionCount() {
			return this.results.length + this.osmRows.length + (this.canAskOsm && this.osm === null ? 1 : 0)
		},

		/** OpenStreetMap's groups: what each asked and with which event, and its `first` row among all the options. None while the search is off. */
		osmGroups() {
			if (!this.canAskOsm) {
				return []
			}
			const first = this.results.length
			const typed = this.places.length === 0 ? null : { state: 'answered', rows: this.places }
			const comuna = { name: 'OpenStreetMap', answer: this.osm ?? typed, ask: 'searchOsm', first }
			return this.osmRegion === null
				? [comuna]
				: [comuna, { name: 'Resto de la región', answer: this.osmRegion, ask: 'searchOsmRegion', first: first + this.osm.rows.length }]
		},

		/** The rows of both groups, in the order the arrows go through them. */
		osmRows() {
			return this.osmGroups.flatMap((group) => group.answer?.rows ?? [])
		},

		/**
		 * The option the arrows have highlighted, for a screen reader to announce
		 * (#213): focus stays in the input, so aria-activedescendant is the only
		 * pointer to the row Enter would take. Nothing highlighted, or the list
		 * closed (blur keeps activeIndex) — no attribute at all, never a dangling id.
		 */
		activeOptionId() {
			if (!this.showDropdown || this.activeIndex < 0) {
				return null
			}
			return `${this.listId}-option-${this.activeIndex}`
		},
	},

	watch: {
		// Another row stands where the arrows were: none is chosen, so that Enter opens no row unseen.
		// The last row, which asks OpenStreetMap, is the same one wherever it goes.
		places(places, before) {
			if (this.osm === null && this.activeIndex >= this.results.length) {
				const last = this.activeIndex === this.results.length + before.length
				this.activeIndex = last ? this.optionCount - 1 : -1
			}
		},

		pending() {
			if (!this.pending && this.enterWaits) {
				this.enterWaits = false
				this.openRow()
			}
		},

		// Leaving the box, or choosing another row, takes back an Enter that waits.
		showDropdown() {
			this.enterWaits = false
		},

		// The records above may fill the list: what OpenStreetMap answers comes into view.
		async osm(osm) {
			if (osm !== null) {
				await this.$nextTick()
				this.$refs.osmGroups?.[0]?.scrollIntoView({ block: 'nearest' })
			}
		},

		// So does the region's, unless it would push away rows of the Comuna someone is reading.
		async osmRegion(osmRegion) {
			if (osmRegion !== null && this.osm.rows.length === 0) {
				await this.$nextTick()
				this.$refs.osmGroups?.at(-1)?.scrollIntoView({ block: 'nearest' })
			}
		},
	},

	methods: {
		onFocusOut({ relatedTarget }) {
			// The list's own link and button take the focus without closing it.
			if (this.$el.contains(relatedTarget)) {
				return
			}
			// Short timeout so mousedown can fire. Cleared by the next focus, or an
			// early blur would hide the list a person has just come back to.
			clearTimeout(this.blurTimer)
			this.blurTimer = setTimeout(() => {
				this.isFocused = false
			}, 200)
		},

		onFocus() {
			clearTimeout(this.blurTimer)
			this.isFocused = true
		},

		clearQuery() {
			this.query = ''
			this.activeIndex = -1
			this.$emit('clear')
			this.$refs.inputRef?.focus()
		},

		async navigateResults(delta) {
			// Choosing a row closed the list: an arrow opens it again.
			this.isFocused = true
			this.enterWaits = false
			const total = this.optionCount
			if (total === 0) {
				return
			}
			// From no row, up goes to the last one.
			this.activeIndex = (Math.max(this.activeIndex, delta < 0 ? 0 : -1) + delta + total) % total
			await this.$nextTick()
			document.getElementById(this.activeOptionId)?.scrollIntoView({ block: 'nearest' })
		},

		/** Enter: open the row the arrows chose, or else the first. A street or place waits for the answer to the text on screen. */
		openRow() {
			if (!this.showDropdown) {
				return
			}
			const index = Math.max(this.activeIndex, 0)
			const osmIndex = index - this.results.length
			if (osmIndex < 0) {
				this.chooseResult(this.results[index])
			} else if (this.activeIndex >= 0 && osmIndex === this.osmRows.length) {
				this.askOsm('searchOsm')
			} else if (this.pending) {
				this.activeIndex = -1
				this.enterWaits = true
			} else if (this.osmRows.length > 0) {
				this.chooseOsm(this.osmRows[osmIndex])
			}
		},

		/** @param {string} event 'searchOsm' or, for the region alone, 'searchOsmRegion' */
		askOsm(event) {
			this.activeIndex = -1
			this.enterWaits = false
			// «Reintentar» leaves with the failure it stands beside, and would take the focus with it.
			this.$refs.inputRef.focus()
			this.$emit(event)
		},

		chooseOsm(result) {
			this.isFocused = false
			this.$emit('selectOsm', result)
		},

		chooseResult(result) {
			this.isFocused = false
			this.$emit('selectAsset', result)
		},
	},
}
</script>

<style scoped>
/*
 * Placed by App.vue's topbar, not by itself: it used to be `absolute` at a fixed
 * `top`/`left`, which stacked on the topbar's own offset and sat the control
 * where another one was also positioned by hand.
 */
.territorio-omnibox {
	position: relative;
	flex: 0 1 392px;
	/* Above the topbar's other controls (1000): on a map the sidebar narrows they
	   wrap under the box, and its list of results is drawn over them. */
	z-index: 1001;
	width: 392px;
	max-width: 100%;
	background: var(--color-main-background);
	color: var(--color-main-text);
	border-radius: var(--border-radius-large);
	box-shadow: 0 2px 6px var(--color-box-shadow);
	box-sizing: border-box;
}

.territorio-omnibox__bar {
	display: flex;
	align-items: center;
	height: 48px;
	padding: 0 6px 0 12px;
	border-bottom: 1px solid var(--color-border);
}

.territorio-omnibox__icon {
	display: flex;
	align-items: center;
	color: var(--color-text-maxcontrast);
	margin-inline-end: 12px;
}

.territorio-omnibox__input {
	flex: 1;
	border: none;
	outline: none;
	font-size: var(--default-font-size);
	color: var(--color-main-text);
	background: transparent;
	padding: 0;
}

.territorio-omnibox__input::placeholder {
	color: var(--color-text-maxcontrast);
}

.territorio-omnibox__dropdown {
	position: absolute;
	top: 100%;
	left: 0;
	right: 0;
	margin-top: 4px;
	background: var(--color-main-background);
	border-radius: var(--border-radius-large);
	box-shadow: 0 4px 12px var(--color-box-shadow);
	max-height: 380px;
	overflow-y: auto;
	z-index: 1001;
	padding: 4px 0;
}

.territorio-omnibox__heading {
	padding: 8px 14px 4px;
	font-size: var(--font-size-small);
	font-weight: 600;
	color: var(--color-text-maxcontrast);
}

.territorio-omnibox__heading a:hover,
.territorio-omnibox__heading a:focus-visible {
	text-decoration: underline;
}

.territorio-omnibox__empty {
	display: flex;
	align-items: center;
	justify-content: space-between;
	padding: 4px 14px 8px;
	color: var(--color-text-maxcontrast);
}

.territorio-omnibox__osm {
	border-top: 1px solid var(--color-border);
}

.territorio-omnibox__ask {
	display: flex;
	align-items: center;
	padding: 10px 14px;
	cursor: pointer;
}

.territorio-omnibox__ask:hover {
	background: var(--color-background-hover);
}

.territorio-omnibox__ask-text {
	flex: 1;
	min-width: 0;
	margin-inline: 12px 8px;
	overflow: hidden;
	text-overflow: ellipsis;
	white-space: nowrap;
}

.territorio-omnibox__item {
	display: flex;
	align-items: center;
	padding: 10px 14px;
	cursor: pointer;
	border-bottom: 1px solid var(--color-border);
	transition: background 0.1s;
}

.territorio-omnibox__item:last-child {
	border-bottom: none;
}

.territorio-omnibox__item:hover,
.territorio-omnibox__item--highlighted {
	background: var(--color-background-hover);
}

.territorio-omnibox__item-icon {
	margin-inline-end: 12px;
	font-size: 1.1rem;
	display: flex;
	align-items: center;
}

.territorio-omnibox__item-info {
	flex: 1;
	min-width: 0;
}

.territorio-omnibox__item-title {
	font-weight: 500;
	color: var(--color-main-text);
	white-space: nowrap;
	overflow: hidden;
	text-overflow: ellipsis;
}

.territorio-omnibox__item-subtitle {
	font-size: var(--font-size-small);
	color: var(--color-text-maxcontrast);
	margin-top: 2px;
	white-space: nowrap;
	overflow: hidden;
	text-overflow: ellipsis;
}

.territorio-omnibox__badge {
	background: var(--color-primary-element-light);
	color: var(--color-primary-element-light-text);
	padding: 1px 6px;
	border-radius: var(--border-radius-small);
	font-size: 0.75rem;
	font-weight: 500;
}
</style>
