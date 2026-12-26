<template>
	<form class="territorio-detail" @submit.prevent="$emit('save')">
		<!--
			Saving and retiring, in one group, first in the form and stuck there
			(issue #35). Retiring used to be the last control of a form whose height
			is the Limit's, so on a real Sector it was 721px below the fold and was
			reported as not existing at all. Sticky rather than merely first, because
			"first" is only above the fold until somebody scrolls.

			Inside the form on purpose: Guardar stays a real `type="submit"`, which is
			the thing that was broken for eight slices.
		-->
		<div v-if="!retired" class="territorio-detail__actions">
			<!-- `type`, not `native-type`. In @nextcloud/vue 9 `type` IS the native
			     button type and `variant` carries the appearance; `nativeType` was the
			     v8 prop and no longer exists, so it fell through as an inert attribute
			     and left the button a type="button" that never submitted its form. -->
			<template v-if="editing || draft.id === null">
				<NcButton variant="primary" :disabled="saving" type="submit">
					<template v-if="saving" #icon>
						<Spinner inButton />
					</template>
					Guardar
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
				<!-- None for a Unidad Vecinal: the clinic reads it from the cadastre and never reshapes it (#316). -->
				<NcButton v-if="!isUnidadVecinal" variant="primary" @click="$emit('update:editing', true)">
					Editar
				</NcButton>
				<NcButton variant="tertiary" @click="$emit('center')">
					Centrar
				</NcButton>
			</template>

			<!-- One click, no confirm step: «Deshacer» on the toast brings the record back (ADR-0005, #316).
			     Nothing to retire until the record exists. -->
			<NcButton
				v-if="draft.id !== null"
				class="territorio-detail__retire"
				variant="tertiary"
				@click="$emit('retire')">
				Retirar
			</NcButton>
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
			<p v-if="size" class="territorio-detail__size">
				{{ size }}
			</p>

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
					<template #icon>
						<NcIconSvgWrapper :path="mdiPhone" />
					</template>
					{{ draft.phone }}
				</NcButton>
				<NcButton
					v-if="draft.email"
					class="territorio-detail__link-btn"
					:href="'mailto:' + draft.email"
					size="small">
					<template #icon>
						<NcIconSvgWrapper :path="mdiEmailOutline" />
					</template>
					{{ draft.email }}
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
				<div v-if="draft.limit" class="territorio-detail__place-row">
					<span class="territorio-detail__place-label">Límite:</span>
					<span>{{ draft.limit }}</span>
				</div>
				<div v-if="isSector && people" class="territorio-detail__place-row">
					<span>{{ people }}</span>
				</div>
			</div>
		</div>

		<!-- Edit Mode Fields -->
		<template v-if="editing || draft.id === null">
			<!-- Subcategoría first, then Nombre and Dirección (#315). -->
			<NcSelect
				v-if="!isDivision || isNewArea"
				v-model="subcategory"
				class="territorio-detail__field"
				inputLabel="Subcategoría"
				:options="subcategoryOptions"
				:clearable="false"
				label="label" />

			<!-- Nothing constrains the name. A CESFAM may call its sectores "3",
		     "Rojo" or "Sector Sur", and Territorio does not know which. -->
			<NcTextField
				v-model="draft.name"
				class="territorio-detail__field"
				label="Nombre"
				required />
			<NcTextField v-model="draft.address" class="territorio-detail__field" label="Dirección (opcional)" />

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

			<NcTextField
				v-if="isSector"
				v-model="draft.limit"
				class="territorio-detail__field"
				label="Límite"
				helperText="Escribe las calles o hitos por donde pasa." />
			<NcTextField
				v-if="isSector"
				v-model="draft.population"
				class="territorio-detail__field"
				label="Población inscrita"
				inputmode="numeric" />
			<NcTextField
				v-if="isSector"
				v-model="draft.populationDate"
				class="territorio-detail__field"
				type="date"
				label="Al" />

			<p v-if="size" class="territorio-detail__field territorio-detail__size">
				{{ size }}
			</p>
			<p v-if="hasShape" class="territorio-detail__field territorio-detail__hint">
				Arrastra un punto medio para sumar un punto; haz clic en un punto para quitarlo.
			</p>

			<fieldset v-if="!hasShape" class="territorio-detail__field territorio-detail__coords">
				<legend>Ubicación</legend>
				<p class="territorio-detail__hint">
					Haz clic en el mapa para colocar el pin. Las coordenadas se guardan automáticamente.
					Un registro sin coordenadas es válido: lo encuentras en el buscador y en «Tabla», no en el mapa.
				</p>
				<!-- The coordinate's one status line: a GPS-dropped Place says where its
				     coordinate came from, in place of the map-click line it never got (#325). -->
				<p class="territorio-detail__hint" role="status">
					{{ gpsNote || (hasCoordinates ? 'Pin colocado en el mapa.' : 'Sin ubicación: puedes agregarla más adelante.') }}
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
					Se deducen de la ubicación. Para corregirlos, corrige el límite.
				</span>
			</p>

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
	</form>
</template>

<script>
import { mdiEmailOutline, mdiPhone } from '@mdi/js'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import NcNoteCard from '@nextcloud/vue/components/NcNoteCard'
import NcSelect from '@nextcloud/vue/components/NcSelect'
import NcTextArea from '@nextcloud/vue/components/NcTextArea'
import NcTextField from '@nextcloud/vue/components/NcTextField'
import { Spinner } from '../aps/spinner.js'
import { nameOf as boundaryName } from '../boundaries.js'
import { populationLine, sizeLine } from '../measure.js'
import {
	DEFAULT_SECTOR_COLOUR,
	divisionsOf,
	indexSubcategories,
	isSectorSubcategory,
	isUnidadVecinalSubcategory,
	subcategoryOptions,
	treeOf,
	UNIDAD_VECINAL_SLUG,
} from '../taxonomy.js'

// Mirrors LocationQuality in PHP. "Absent" is missing on purpose: it is derived
// from having no geometry, and these options only appear when there is one.
const QUALITIES = [
	{ id: 'exacta', label: 'Exacta' },
	{ id: 'aproximada', label: 'Aproximada' },
]

export default {
	name: 'FeatureDetail',

	components: { NcButton, NcIconSvgWrapper, NcNoteCard, NcSelect, NcTextArea, NcTextField, Spinner },

	props: {
		retired: { type: Boolean, default: false },
		draft: { type: Object, required: true },
		// App's, not this form's: whether the next map click places the record
		// (#194) and whether the map lets its shape be reshaped (#195) depend on
		// it. «Editar» and «Cancelar» ask for it through `update:editing`, and App
		// alone clears it. A new record (id null) is editable without it.
		editing: { type: Boolean, default: false },
		taxonomy: { type: Array, required: true },
		divisions: { type: Array, default: () => [] },
		saving: { type: Boolean, default: false },
		error: { type: String, default: '' },
		// The one line a GPS-dropped Place's form shows (#325): the accuracy and the
		// Exactitud it earned. App owns it, with the place's own lifetime.
		gpsNote: { type: String, default: '' },
	},

	emits: ['save', 'retire', 'center', 'update:editing'],

	setup() {
		return { mdiEmailOutline, mdiPhone }
	},

	computed: {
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
			const options = subcategoryOptions(treeOf(this.taxonomy))
			if (!this.isNewArea) {
				return options
			}
			// A new drawn area may also be filed as a Sector or an Área personalizada (#319).
			// Never as a Unidad Vecinal, which the cadastre draws.
			const divisions = divisionsOf(this.taxonomy)
				.filter((division) => division.slug !== UNIDAD_VECINAL_SLUG)
			return [...options, ...divisions.map(({ id, label }) => ({ id, label }))]
		},

		isNewArea() {
			return this.draft.id === null && this.draft.geometry?.type === 'Polygon'
		},

		/** A Route's length or a Zone's surface (#319). */
		size() {
			return this.draft.geometry === null ? '' : sizeLine(this.draft.geometry)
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
		 * taxonomy.js, because draft.js asks it too, for the Limit (#24).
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

		people() {
			return populationLine(this.draft.population, this.draft.populationDate)
		},

		isUnidadVecinal() {
			return isUnidadVecinalSubcategory(this.taxonomy, this.draft.subcategoryId)
		},

		/** What the record's Sector is called, or that it is in none. */
		sectorName() {
			return this.nameOf(this.draft.sectorId)
		},

		unidadVecinalName() {
			return this.nameOf(this.draft.unidadVecinalId)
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
				// Only a Sector is tinted by hand: a tint tried on a new one goes with it.
				if (this.isNewArea && !this.isSector) {
					this.draft.colour = null
				}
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

	methods: {
		/**
		 * The shared resolver (boundaries.js), so this and the Tabla say one thing.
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
 * Stuck at the top of the Detalles tab. The tab (`.app-sidebar__tab`) is the
 * element that scrolls, so `top: 0` pins this bar there, and the form's height
 * stops deciding whether a person can reach the controls (issue #35). Same shape as
 * the sticky summary in CapasPanel.vue.
 *
 * This only holds while the form is the whole of what scrolls, because sticky is
 * bounded by its containing block — which is the form.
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
</style>
