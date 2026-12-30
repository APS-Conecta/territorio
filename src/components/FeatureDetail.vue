<template>
	<form class="territorio-detail" @submit.prevent="$emit('save')">
		<!--
			Saving and cancelling, first in the form and stuck there (#35). Sticky rather
			than merely first, because "first" is only above the fold until somebody scrolls.

			Inside the form on purpose: Guardar stays a real `type="submit"`, which is
			the thing that was broken for eight slices.
		-->
		<div v-if="editing || draft.id === null" class="territorio-detail__actions">
			<!-- `type`, not `native-type`. In @nextcloud/vue 9 `type` IS the native
			     button type and `variant` carries the appearance; `nativeType` was the
			     v8 prop and no longer exists, so it fell through as an inert attribute
			     and left the button a type="button" that never submitted its form. -->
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
		</div>

		<NcNoteCard v-if="error" class="territorio-detail__error" type="error">
			{{ error }}
		</NcNoteCard>

		<!-- Inspection Mode: Place Card -->
		<div v-if="!editing && draft.id !== null" class="territorio-detail__inspection">
			<ul v-if="lines.length > 0" class="territorio-detail__place-fields">
				<li v-for="line in lines" :key="line.label" class="territorio-detail__place-row">
					<NcIconSvgWrapper inline :name="line.label" :path="line.icon" />
					<a v-if="line.href" :href="line.href">{{ line.text }}</a>
					<span v-else>
						{{ line.text }}
						<span v-if="line.detail" class="territorio-detail__place-detail">{{ line.detail }}</span>
					</span>
				</li>
			</ul>

			<div v-if="!isDivision" class="territorio-detail__place-chips">
				<span v-if="sectorName" class="territorio-detail__place-chip">Sector: {{ sectorName }}</span>
				<span v-if="unidadVecinalName" class="territorio-detail__place-chip">UV: {{ unidadVecinalName }}</span>
			</div>

			<p v-if="lastChange" class="territorio-detail__last-change">
				Último cambio: {{ byWhom(lastChange) }}
			</p>
		</div>

		<!-- Edit Mode Fields -->
		<template v-if="editing || draft.id === null">
			<!-- The accuracy and the Exactitud a GPS-dropped Place got (#325). Always drawn, so a screen reader hears it arrive. -->
			<p class="territorio-detail__hint" role="status">
				{{ gpsNote }}
			</p>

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

			<NcTextField v-model="draft.address" class="territorio-detail__field" label="Dirección" />
			<div class="territorio-detail__pair">
				<NcTextField v-model="draft.phone" label="Teléfono" />
				<NcTextField v-model="draft.email" label="Correo" />
			</div>
			<NcTextField v-model="draft.openingHours" class="territorio-detail__field" label="Horario" />
			<div class="territorio-detail__pair">
				<NcTextField v-model="draft.contactPerson" class="territorio-detail__contact" label="Persona de contacto" />
				<NcTextField v-model="draft.contactRole" label="Cargo" />
			</div>
			<NcTextArea v-model="draft.notes" class="territorio-detail__field" label="Notas" />

			<details ref="folded" class="territorio-detail__section">
				<summary>Coordenadas y fuente</summary>
				<template v-if="!hasShape">
					<div class="territorio-detail__pair">
						<NcTextField v-model="draft.lat" label="Latitud" inputmode="decimal" />
						<NcTextField v-model="draft.lon" label="Longitud" inputmode="decimal" />
					</div>
					<template v-if="hasCoordinates">
						<NcSelect
							v-model="quality"
							class="territorio-detail__field"
							inputLabel="Exactitud"
							:options="qualityOptions"
							:clearable="false"
							label="label" />
						<NcButton class="territorio-detail__field" @click="clearCoordinates">
							Quitar coordenadas
						</NcButton>
					</template>
				</template>
				<NcTextField v-model="draft.sourceRef" class="territorio-detail__field" label="Fuente" />
			</details>
		</template>
	</form>
</template>

<script>
import {
	mdiAccountGroupOutline,
	mdiAccountOutline,
	mdiBookOpenVariantOutline,
	mdiClockOutline,
	mdiEmailOutline,
	mdiMapMarkerOutline,
	mdiNoteTextOutline,
	mdiPhoneOutline,
	mdiRuler,
	mdiVectorPolygon,
} from '@mdi/js'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import NcNoteCard from '@nextcloud/vue/components/NcNoteCard'
import NcSelect from '@nextcloud/vue/components/NcSelect'
import NcTextArea from '@nextcloud/vue/components/NcTextArea'
import NcTextField from '@nextcloud/vue/components/NcTextField'
import { Spinner } from '../aps/spinner.js'
import { nameOf as boundaryName } from '../boundaries.js'
import { populationLine, sizeLine, sizeOf } from '../measure.js'
import {
	DEFAULT_SECTOR_COLOUR,
	divisionsOf,
	isSectorSubcategory,
	subcategoryOptions,
	treeOf,
	UNIDAD_VECINAL_SLUG,
} from '../taxonomy.js'
import { byWhom } from '../when.js'

// Mirrors LocationQuality in PHP. "Absent" is missing on purpose: it is derived
// from having no geometry, and these options only appear when there is one.
const QUALITIES = [
	{ id: 'exacta', label: 'Exacta' },
	{ id: 'aproximada', label: 'Aproximada' },
]

/**
 * @param {string} phone as stored
 * @return {string} the link that calls it, or '' for a text that is not one phone number:
 *   a Chilean one has at most ten digits after its 56, so more are a second number or an
 *   extension; only another country's «+» allows 15
 */
function telHref(phone) {
	const digits = phone.replace(/[\s().-]/g, '')
	return /^(?:(?:\+?56)?\d{3,10}|\+(?!56)\d{3,15})$/.test(digits) ? `tel:${digits}` : ''
}

/**
 * @param {string} email as stored
 * @return {string} the link that writes to it, or '' for a text that is not one plain address:
 *   what follows a «?» would fill in the message
 */
function mailHref(email) {
	return /^[\w.+-]+@[\w.-]+$/.test(email) ? `mailto:${email}` : ''
}

export default {
	name: 'FeatureDetail',

	components: { NcButton, NcIconSvgWrapper, NcNoteCard, NcSelect, NcTextArea, NcTextField, Spinner },

	props: {
		draft: { type: Object, required: true },
		// App's, not this form's: whether the next map click places the record
		// (#194) and whether the map lets its shape be reshaped (#195) depend on
		// it. «Cancelar» asks for it through `update:editing`, and App alone clears
		// it. A new record (id null) is editable without it.
		editing: { type: Boolean, default: false },
		taxonomy: { type: Array, required: true },
		divisions: { type: Array, default: () => [] },
		saving: { type: Boolean, default: false },
		error: { type: String, default: '' },
		// The one line a GPS-dropped Place's form shows (#325): the accuracy and the
		// Exactitud it earned. App owns it, with the place's own lifetime.
		gpsNote: { type: String, default: '' },
		// The newest entry of the history App reads for Historial; none until it is read.
		lastChange: { type: Object, default: null },
	},

	emits: ['save', 'update:editing'],

	computed: {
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

		/** What is recorded, in the card's order; a field without a value has no line. */
		lines() {
			const { draft } = this
			const size = draft.geometry === null ? null : sizeOf(draft.geometry)
			return [
				{ label: 'Dirección', icon: mdiMapMarkerOutline, text: draft.address },
				{ label: 'Horario', icon: mdiClockOutline, text: draft.openingHours },
				{ label: 'Teléfono', icon: mdiPhoneOutline, text: draft.phone, href: telHref(draft.phone) },
				{ label: 'Correo', icon: mdiEmailOutline, text: draft.email, href: mailHref(draft.email) },
				{ label: 'Persona de contacto', icon: mdiAccountOutline, text: draft.contactPerson, detail: draft.contactRole },
				{ label: 'Notas', icon: mdiNoteTextOutline, text: draft.notes },
				{ label: 'Fuente', icon: mdiBookOpenVariantOutline, text: draft.sourceRef },
				{ icon: mdiRuler, ...size },
				{ label: 'Límite', icon: mdiVectorPolygon, text: draft.limit },
				{ label: 'Población inscrita', icon: mdiAccountGroupOutline, text: this.isSector ? populationLine(draft.population, draft.populationDate) : '' },
			].filter((line) => line.text || line.detail)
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

	watch: {
		// The refused field may be in the folded section, and the refusal only names it in words.
		error(message) {
			if (message && this.$refs.folded) {
				this.$refs.folded.open = true
			}
		},
	},

	methods: {
		byWhom,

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

/* NcTextField's own 6px make up the rest of a field's 12px. */
.territorio-detail__pair {
	display: flex;
	gap: 8px;
	margin-top: 6px;
}

/* Wider than «Cargo» beside it, so its longer label is read whole. */
.territorio-detail__pair .territorio-detail__contact {
	flex: 0 0 60%;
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
 * What a refused save says stays readable wherever the form is scrolled to: stuck
 * below the action group, whose one row of buttons, padding and border it clears.
 */
.territorio-detail__error {
	position: sticky;
	top: calc(var(--default-clickable-area) + 17px);
	z-index: 1;
}

.territorio-detail__hint {
	color: var(--color-text-maxcontrast);
	font-size: 0.9em;
	margin-bottom: 8px;
}

.territorio-detail__inspection {
	padding: 12px 4px;
}

.territorio-detail__place-chips {
	display: flex;
	flex-wrap: wrap;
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

.territorio-detail__place-fields {
	display: flex;
	flex-direction: column;
	gap: 14px;
	margin-bottom: 14px;
	padding-bottom: 14px;
	border-bottom: 1px solid var(--color-border);
	list-style: none;
	font-size: var(--default-font-size);
	color: var(--color-main-text);
}

.territorio-detail__place-row {
	display: flex;
	align-items: flex-start;
	gap: 12px;
	overflow-wrap: anywhere;
}

.territorio-detail__place-row a {
	text-decoration: underline;
}

.territorio-detail__place-detail {
	display: block;
}

.territorio-detail__place-detail,
.territorio-detail__last-change {
	font-size: var(--font-size-small);
	color: var(--color-text-maxcontrast);
}
</style>
