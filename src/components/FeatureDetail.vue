<template>
	<form class="territorio-detail" @submit.prevent="$emit('save')">
		<!--
			Saving and retiring, in one group, first in the form and stuck there
			(issue #35). Retiring used to be the last control of a form whose height
			is the Limit's, so on a real Sector it was 721px below the fold and was
			reported as not existing at all. Sticky rather than merely first, because
			"first" is only above the fold until somebody scrolls.

			Inside the form on purpose: Guardar stays a real `type="submit"`, which is
			the thing that was broken for eight slices, and the confirm step keeps
			working exactly as it did beside it.
		-->
		<!--
			The way back to the list. The panel shows the list OR a record, so with
			nothing here an opened record — and a retired one, which has no action
			group — could not be left: App.vue listened for `cancel` and nothing
			ever sent it. Outside the action group because a retired record has none.
		-->
		<NcButton
			class="territorio-detail__back"
			variant="tertiary"
			type="button"
			@click="$emit('cancel')">
			← Volver a la lista
		</NcButton>
		<div v-if="!retired" class="territorio-detail__actions">
			<!-- `type`, not `native-type`. In @nextcloud/vue 9 `type` IS the native
			     button type and `variant` carries the appearance; `nativeType` was the
			     v8 prop and no longer exists, so it fell through as an inert attribute
			     and left the button a type="button" that never submitted its form. -->
			<template v-if="editing || draft.id === null">
				<NcButton variant="primary" :disabled="saving" type="submit">
					{{ saving ? 'Guardando…' : 'Guardar' }}
				</NcButton>
				<NcButton
					v-if="draft.id !== null"
					variant="tertiary"
					:disabled="saving"
					@click="$emit('update:editing', false)">
					Cancelar
				</NcButton>
			</template>
			<template v-else>
				<NcButton variant="primary" @click="$emit('update:editing', true)">
					Editar
				</NcButton>
				<NcButton variant="tertiary" @click="$emit('center')">
					Centrar
				</NcButton>
			</template>

			<!-- Two-step, inline. Never a browser confirm(): it blocks the page, and
			     there is nothing irreversible to warn about anyway — retiring keeps
			     the record and its history (ADR-0005). The two steps matter more now
			     that the destructive button sits beside the primary one, so they stay
			     exactly as they were. Nothing to retire until the record exists. -->
			<template v-if="draft.id !== null">
				<NcButton
					v-if="!confirmingRetire"
					class="territorio-detail__retire"
					variant="tertiary"
					@click="confirmingRetire = true">
					Retirar del mapa
				</NcButton>

				<template v-else>
					<p class="territorio-detail__hint territorio-detail__confirm">
						Se retira del mapa y de la lista. No se borra: conserva su historial y
						se puede restaurar.
					</p>
					<NcButton variant="error" @click="$emit('retire')">
						Retirar
					</NcButton>
					<NcButton variant="tertiary" @click="confirmingRetire = false">
						Cancelar
					</NcButton>
				</template>
			</template>
		</div>

		<NcNoteCard v-if="error" type="error">
			{{ error }}
		</NcNoteCard>

		<!-- Inspection Mode: Place Card -->
		<div v-if="!editing && draft.id !== null" class="territorio-detail__inspection">
			<div class="territorio-detail__place-badge">
				{{ currentSubcategoryLabel }}
			</div>
			<h2 class="territorio-detail__place-title">
				{{ draft.name }}
			</h2>

			<div v-if="!isDivision" class="territorio-detail__place-chips">
				<span v-if="sectorName" class="territorio-detail__place-chip">Sector: {{ sectorName }}</span>
				<span v-if="unidadVecinalName" class="territorio-detail__place-chip">UV: {{ unidadVecinalName }}</span>
			</div>

			<div v-if="draft.phone || draft.email" class="territorio-detail__place-links">
				<NcButton
					v-if="draft.phone"
					class="territorio-detail__link-btn"
					:href="'tel:' + draft.phone"
					size="small">
					📞 {{ draft.phone }}
				</NcButton>
				<NcButton
					v-if="draft.email"
					class="territorio-detail__link-btn"
					:href="'mailto:' + draft.email"
					size="small">
					✉️ {{ draft.email }}
				</NcButton>
			</div>

			<div class="territorio-detail__place-fields">
				<div v-if="draft.address" class="territorio-detail__place-row">
					<span class="territorio-detail__place-label">Dirección:</span>
					<span>{{ draft.address }}</span>
				</div>
				<div v-if="draft.openingHours" class="territorio-detail__place-row">
					<span class="territorio-detail__place-label">Horario:</span>
					<span>{{ draft.openingHours }}</span>
				</div>
				<div v-if="draft.contactPerson" class="territorio-detail__place-row">
					<span class="territorio-detail__place-label">Contacto:</span>
					<span>{{ draft.contactPerson }} <template v-if="draft.contactRole">({{ draft.contactRole }})</template></span>
				</div>
				<div v-if="draft.notes" class="territorio-detail__place-row">
					<span class="territorio-detail__place-label">Notas:</span>
					<span>{{ draft.notes }}</span>
				</div>
				<div v-if="draft.sourceRef" class="territorio-detail__place-row">
					<span class="territorio-detail__place-label">Fuente:</span>
					<span>{{ draft.sourceRef }}</span>
				</div>
			</div>
		</div>

		<!-- Edit Mode Fields -->
		<template v-if="editing || draft.id === null">
			<!-- Proactive Duplicate Shield Warning -->
			<NcNoteCard v-if="duplicateCandidate" type="warning" class="territorio-detail__duplicate-alert">
				<strong>⚠️ Posible duplicado detectado:</strong>
				Existe un registro similar («{{ duplicateCandidate.feature.name }}») a {{ Math.round(duplicateCandidate.distance) }} metros.
			</NcNoteCard>

			<NcTextField v-model="draft.name" label="Nombre" required />

			<!-- Nothing constrains the name. A CESFAM may call its sectores "3",
		     "Rojo" or "Sector Sur", and Territorio does not know which. -->

			<NcSelect
				v-if="!isDivision"
				v-model="subcategory"
				class="territorio-detail__field"
				inputLabel="Subcategoría"
				:options="subcategoryOptions"
				:clearable="false"
				label="label" />

			<!-- Native colour input: the browser already has a picker, and it is one
		     line against a component to configure.

		     A Sector, not any division (#24). A Unidad Vecinal is read from the
		     national cadastre and never drawn by the clinic (CONTEXT.md), so
		     offering to recolour one is an editing affordance on a record the
		     domain says is read-only — and a colour is not a Local override,
		     which CONTEXT.md defines as an edit that "states what is true on the
		     ground". -->
			<label v-if="isSector" class="territorio-detail__field territorio-detail__colour">
				<span>Color</span>
				<input v-model="colour" type="color">
			</label>

			<p v-if="hasShape" class="territorio-detail__field territorio-detail__hint">
				El límite se dibuja en el mapa. Arrastre los vértices para ajustarlo;
				se pegan a los bordes ya dibujados.
			</p>

			<!-- Provenance, never a warning (issue #50). The Limit records intent and
		     the geometry records the agreed line: they stop matching the moment
		     somebody drags a vertex, and that is expected rather than drift to be
		     corrected (CONTEXT.md). So it reads as a plain hint like the one above
		     it — no colour, no icon, nothing offering to put anything right. -->
			<p
				v-if="boundaryProvenance"
				class="territorio-detail__field territorio-detail__hint"
				data-testid="boundary-provenance">
				{{ boundaryProvenance }}
			</p>

			<fieldset v-if="!hasShape" class="territorio-detail__field territorio-detail__coords">
				<legend>Ubicación</legend>
				<p class="territorio-detail__hint">
					Haga clic en el mapa para colocar el pin. Las coordenadas se guardan automáticamente.
					Un registro sin coordenadas es válido: aparece en la lista y no en el mapa.
				</p>
				<p class="territorio-detail__hint" role="status">
					{{ hasCoordinates ? 'Pin colocado en el mapa.' : 'Sin ubicación: puede agregarla más adelante.' }}
				</p>
				<details class="territorio-detail__section">
					<summary>Coordenadas y exactitud (opcional)</summary>
					<div class="territorio-detail__coords-row">
						<NcTextField v-model="draft.lat" label="Latitud" inputmode="decimal" />
						<NcTextField v-model="draft.lon" label="Longitud" inputmode="decimal" />
					</div>
					<NcButton
						v-if="hasCoordinates"
						class="territorio-detail__field"
						@click="clearCoordinates">
						Quitar coordenadas
					</NcButton>

					<NcSelect
						v-if="hasCoordinates"
						v-model="quality"
						class="territorio-detail__field"
						inputLabel="Exactitud"
						:options="qualityOptions"
						:clearable="false"
						label="label" />
				</details>
			</fieldset>

			<!--
			Shown, never editable (ADR-0008). Both are derived from where the record
			is: correcting one means correcting a boundary, which is the honest fix,
			and a box to type into here would be a promise the app cannot keep.
		-->
			<p v-if="!isDivision" class="territorio-detail__field territorio-detail__derived">
				<span>Sector: <strong>{{ sectorName }}</strong></span>
				<span>Unidad Vecinal: <strong>{{ unidadVecinalName }}</strong></span>
				<span class="territorio-detail__hint">
					Se deducen de la ubicación. Para corregirlos, corrija el límite.
				</span>
			</p>

			<NcTextField v-model="draft.address" class="territorio-detail__field" label="Dirección (opcional)" />

			<details class="territorio-detail__section">
				<summary>Contacto (opcional)</summary>
				<NcTextField v-model="draft.phone" class="territorio-detail__field" label="Teléfono" />
				<NcTextField v-model="draft.email" class="territorio-detail__field" label="Correo" />
				<NcTextField v-model="draft.contactPerson" class="territorio-detail__field" label="Persona de contacto" />
				<NcTextField v-model="draft.contactRole" class="territorio-detail__field" label="Cargo" />
			</details>

			<details class="territorio-detail__section">
				<summary>Más información (opcional)</summary>
				<NcTextField v-model="draft.openingHours" class="territorio-detail__field" label="Horario" />
				<NcTextField v-model="draft.sourceRef" class="territorio-detail__field" label="Fuente" />
				<NcTextArea v-model="draft.notes" class="territorio-detail__field" label="Notas" />
			</details>
		</template>

		<FeatureHistory
			v-if="draft.id !== null"
			:entries="history"
			:taxonomy="taxonomy"
			:divisions="divisions"
			:failed="historyFailed"
			@retry="$emit('retry')" />

		<!--
			The Limit editor goes here, not beside this component (issue #35).
			`position: sticky` is bounded by its containing block, and this form is
			the action group's: with the editor rendered as a SIBLING of the form,
			scrolling past the form's own height carried the group away with it —
			measured at y=-420px on a 620px screen. It is also the same record: the
			Limit the editor changes is part of the draft Guardar saves.
		-->
		<slot />
	</form>
</template>

<script>
import NcButton from '@nextcloud/vue/components/NcButton'
import NcNoteCard from '@nextcloud/vue/components/NcNoteCard'
import NcSelect from '@nextcloud/vue/components/NcSelect'
import NcTextArea from '@nextcloud/vue/components/NcTextArea'
import NcTextField from '@nextcloud/vue/components/NcTextField'
import FeatureHistory from './FeatureHistory.vue'
import { findDuplicateCandidate } from '../assets.js'
import { nameOf as boundaryName } from '../boundaries.js'
import { provenance } from '../limit.js'
import {
	DEFAULT_SECTOR_COLOUR,
	divisionsOf,
	indexSubcategories,
	isSectorSubcategory,
	subcategoryOptions,
	treeOf,
} from '../taxonomy.js'

// Mirrors LocationQuality in PHP. "Absent" is missing on purpose: it is derived
// from having no geometry, and these options only appear when there is one.
const QUALITIES = [
	{ id: 'exacta', label: 'Exacta' },
	{ id: 'aproximada', label: 'Aproximada' },
]

export default {
	name: 'FeatureDetail',

	components: { FeatureHistory, NcButton, NcNoteCard, NcSelect, NcTextArea, NcTextField },

	props: {
		history: { type: Array, default: () => [] },
		historyFailed: { type: Boolean, default: false },
		retired: { type: Boolean, default: false },
		draft: { type: Object, required: true },
		// App's, not this form's: whether the next map click places the record
		// (#194) and whether the map lets its shape be reshaped (#195) depend on
		// it. «Editar» and «Cancelar» ask for it through `update:editing`, and App
		// alone clears it. A new record (id null) is editable without it.
		editing: { type: Boolean, default: false },
		taxonomy: { type: Array, required: true },
		divisions: { type: Array, default: () => [] },
		features: { type: Array, default: () => [] },
		saving: { type: Boolean, default: false },
		error: { type: String, default: '' },
	},

	emits: ['save', 'retire', 'retry', 'center', 'cancel', 'update:editing'],

	data() {
		return {
			confirmingRetire: false,
		}
	},

	computed: {
		duplicateCandidate() {
			if (!this.features || this.features.length === 0) {
				return null
			}
			return findDuplicateCandidate(this.draft, this.features)
		},

		subcategories() {
			return indexSubcategories(this.taxonomy)
		},

		currentSubcategoryLabel() {
			return this.subcategories.get(this.draft.subcategoryId)?.label ?? 'Lugar'
		},

		/**
		 * The tree only. A territorial division is not something a record is
		 * reclassified INTO — filing a colegio as a Sector would put it behind the
		 * Sectores toggle and colour it like a boundary.
		 */
		subcategoryOptions() {
			return subcategoryOptions(treeOf(this.taxonomy))
		},

		/**
		 * A territorial division: it is what it is, so there is no Subcategoría to
		 * choose, and its Sector and Unidad Vecinal are itself rather than
		 * something derived from where it sits.
		 */
		isDivision() {
			return divisionsOf(this.taxonomy)
				.some((division) => division.id === this.draft.subcategoryId)
		},

		/**
		 * A Sector, and not merely any division — the rule itself lives in
		 * taxonomy.js, because App.vue asks it too, for the Limit picker (#24).
		 *
		 * A Unidad Vecinal that already carries a colour KEEPS it: nothing here
		 * clears it and there is no migration. It simply has nowhere left to
		 * render — under #21 a Unidad Vecinal draws with no fill, and under #29
		 * the list draws it as a ring. That is the same treatment #29 gives the
		 * seeded `#334155`: inert data, nothing destroyed.
		 */
		isSector() {
			return isSectorSubcategory(this.taxonomy, this.draft.subcategoryId)
		},

		/** What the record's Sector is called, or that it is in none. */
		sectorName() {
			return this.nameOf(this.draft.sectorId)
		},

		unidadVecinalName() {
			return this.nameOf(this.draft.unidadVecinalId)
		},

		/**
		 * How this Sector's line came to be, in one sentence (issue #50).
		 *
		 * Sectores only, and `draft.limit` is what says so — App.vue puts the
		 * Limit on a draft exactly when the record is a Sector, and it is already
		 * the app's own test for it (`editingLimit`, `payload()`). A Place's
		 * history carries geometry edits too, and reading them the same way would
		 * tell somebody a clinic was drawn by hand.
		 *
		 * `datasetId` decides the one thing history cannot: an imported Sector's
		 * creation records `geometry` and no Limit, byte for byte a hand-drawn
		 * one's, so without it a boundary the municipality published was told to
		 * the user as drawn by hand (issue #50, ADR-0018). A record being made has
		 * no Dataset and no `datasetId` on its draft at all, hence the truthiness
		 * test rather than a comparison against null.
		 */
		boundaryProvenance() {
			return this.draft.limit === undefined
				? ''
				: provenance(this.history, Boolean(this.draft.datasetId))
		},

		/** Drawn on the map rather than typed as a coordinate. */
		hasShape() {
			// `null`, never undefined: blankDraft, draftFrom and payload all coerce it (draft.js).
			return this.draft.geometry !== null
		},

		/**
		 * A colour input has no empty state — left with a null it shows black while
		 * the record would save with no colour at all, so what is on screen is not
		 * what is stored. Reading through the default keeps the two the same.
		 */
		colour: {
			get() {
				return this.draft.colour ?? DEFAULT_SECTOR_COLOUR
			},

			set(value) {
				this.draft.colour = value
			},
		},

		qualityOptions() {
			return QUALITIES
		},

		subcategory: {
			get() {
				return this.subcategoryOptions.find((option) => option.id === this.draft.subcategoryId) ?? null
			},

			set(option) {
				this.draft.subcategoryId = option?.id ?? null
			},
		},

		quality: {
			get() {
				return QUALITIES.find((option) => option.id === this.draft.locationQuality) ?? QUALITIES[0]
			},

			set(option) {
				this.draft.locationQuality = option?.id ?? 'exacta'
			},
		},

		hasCoordinates() {
			return String(this.draft.lat).trim() !== '' && String(this.draft.lon).trim() !== ''
		},
	},

	watch: {
		'draft.id': function() {
			this.confirmingRetire = false
		},
	},

	methods: {
		/**
		 * The shared resolver (boundaries.js), so this and the Índice say one thing.
		 *
		 * @param id
		 */
		nameOf(id) {
			return boundaryName(this.divisions, id)
		},

		clearCoordinates() {
			this.draft.lat = ''
			this.draft.lon = ''
		},
	},
}
</script>

<style scoped>
.territorio-detail {
	padding: 0 4px 16px;
}

.territorio-detail__field {
	margin-top: 12px;
}

.territorio-detail__section {
	margin-top: 12px;
}

.territorio-detail__section summary {
	cursor: pointer;
	font-weight: bold;
	padding: 6px 0;
}

.territorio-detail__derived {
	display: flex;
	flex-direction: column;
	gap: 2px;
}

.territorio-detail__colour {
	display: flex;
	align-items: center;
	gap: 8px;
}

.territorio-detail__colour input {
	inline-size: 48px;
	block-size: 32px;
	padding: 2px;
}

.territorio-detail__coords {
	border: 1px solid var(--color-border);
	border-radius: var(--border-radius-large, 8px);
	padding: 8px 12px 12px;
}

.territorio-detail__coords legend {
	padding: 0 4px;
	font-weight: bold;
}

.territorio-detail__coords-row {
	display: flex;
	gap: 8px;
}

/*
 * Stuck under the sidebar header. `.app-sidebar` is the element that scrolls —
 * the header scrolls with the content — so `top: 0` pins this bar to the top of
 * the sidebar as soon as the header has passed it, and the form's height stops
 * deciding whether a person can reach the controls (issue #35). Same shape as
 * the sticky summary in CapasPanel.vue.
 *
 * This only holds while the form is the whole of what scrolls, because sticky is
 * bounded by its containing block — which is the form. That is why the Limit
 * editor is slotted INSIDE it rather than rendered beside it; measured, with the
 * editor as a sibling this bar left the screen at y=-420px on a 620px viewport.
 *
 * The negative inline margin cancels the form's 4px padding, so nothing scrolls
 * past in the gutters either side of an opaque bar.
 */
.territorio-detail__actions {
	position: sticky;
	top: 0;
	z-index: 1;
	margin: 0 -4px 4px;
	padding: 8px 4px;
	background: var(--color-main-background);
	border-bottom: 1px solid var(--color-border);
	display: flex;
	flex-wrap: wrap;
	gap: 8px;
	align-items: center;
}

/*
 * Destructive, and not the primary action: an outline in the error colour beside
 * the filled Guardar. `tertiary` is transparent with a transparent border, so
 * colouring the border is what draws the outline.
 *
 * `--color-error-text` (#8A0000), NOT `--color-error`. In this Nextcloud
 * `--color-error` is #FFE7E7 — the pale tint an error BANNER is filled with, a
 * background colour — so the button came out at 1.18:1 against the bar, which is
 * near-white text on white: measured in the browser, not read off a stylesheet.
 * `--color-error-text` is the theme's readable foreground red and flips with the
 * theme the same way. The browser gate asserts the contrast now.
 *
 * Selected through the group rather than on its own: NcButton's own
 * `.button-vue--tertiary[data-v-…]` has the same specificity as a bare scoped
 * class, so which one won would come down to the order style-loader happened to
 * inject them in — an outline that is there or not there depending on the build.
 */
.territorio-detail__actions .territorio-detail__retire {
	border-color: var(--color-error-text);
	color: var(--color-error-text);
}

/*
 * Its own row, so the promise reads as a sentence rather than as a label
 * squeezed between two buttons. The gap already separates the rows, so it drops
 * the hint's bottom margin.
 *
 * Selected through the group for the same reason the retire button is: the
 * paragraph carries `territorio-detail__hint` too, and under `scoped` a bare
 * class ties with it on specificity — `.territorio-detail__hint` is declared
 * after this rule and would win the tie, leaving `margin-bottom: 0` dead.
 */
.territorio-detail__actions .territorio-detail__confirm {
	flex-basis: 100%;
	margin-bottom: 0;
}

.territorio-detail__hint {
	color: var(--color-text-maxcontrast);
	font-size: 0.9em;
	margin-bottom: 8px;
}

.territorio-detail__inspection {
	padding: 12px 4px;
	border-bottom: 1px solid var(--color-border);
	margin-bottom: 12px;
}

.territorio-detail__place-badge {
	display: inline-block;
	background: var(--color-primary-element-light);
	color: var(--color-primary-element-light-text);
	padding: 2px 8px;
	border-radius: var(--border-radius);
	font-size: var(--font-size-small);
	font-weight: 600;
	margin-bottom: 6px;
}

.territorio-detail__place-title {
	font-size: 1.4em;
	font-weight: 700;
	color: var(--color-main-text);
	margin: 0 0 8px;
}

.territorio-detail__place-chips {
	display: flex;
	gap: 6px;
	margin-bottom: 12px;
}

.territorio-detail__place-chip {
	font-size: var(--font-size-small);
	background: var(--color-background-dark);
	color: var(--color-text-maxcontrast);
	padding: 2px 8px;
	border-radius: 12px;
	font-weight: 500;
}

.territorio-detail__place-links {
	display: flex;
	gap: 8px;
	margin-bottom: 14px;
}

.territorio-detail__place-fields {
	display: flex;
	flex-direction: column;
	gap: 8px;
	font-size: var(--default-font-size);
	color: var(--color-main-text);
}

.territorio-detail__place-row {
	display: flex;
	align-items: baseline;
	gap: 8px;
}

.territorio-detail__place-label {
	font-weight: 600;
	color: var(--color-text-maxcontrast);
	min-width: 75px;
}

.territorio-detail__duplicate-alert {
	margin-bottom: 12px;
}
</style>
