<template>
	<NcContent
		appName="territorio"
		data-theme-light
		class="territorio-light-theme"
		:class="{ 'territorio-phone': phone }">
		<NcAppNavigation class="territorio-navigation">
			<NcAppNavigationList class="territorio-navigation__panes">
				<NcAppNavigationItem
					v-for="entry in PANES"
					:key="entry.id"
					:name="entry.name"
					:active="pane === entry.id"
					@click.prevent="pane = entry.id; settleNavigation()">
					<template #icon>
						<NcIconSvgWrapper :path="entry.icon" />
					</template>
				</NcAppNavigationItem>
			</NcAppNavigationList>

			<!-- The list of the Features in view and its actions, on Mapa alone. -->
			<div v-show="pane === 'mapa'" class="territorio-navigation__list">
				<div v-if="mapAnalysisFilter" class="territorio-analysis-selection">
					<span>Resultados de Análisis</span>
					<NcButton variant="tertiary" @click="clearAnalysisSelection">
						Ver todo el mapa
					</NcButton>
				</div>
				<FeatureList
					:features="liveFiltered"
					:taxonomy="taxonomy"
					:divisions="divisions"
					:selectedId="selectedId"
					:sectorId="filter.sectorId ?? ''"
					:extent="extent"
					@select="selectAndPan"
					@update:sectorId="setMapSector" />
			</div>
		</NcAppNavigation>

		<NcAppContent class="territorio-content">
			<!--
				A refusal with no draft open has nowhere else to go: the sidebar
				that normally shows `error` only exists while one is open.
			-->
			<NcNoteCard
				v-if="draft === null && error !== ''"
				type="error"
				class="territorio-main__error">
				{{ error }}
			</NcNoteCard>
			<ErrorBoundary>
				<div class="territorio-app-viewport">
					<!-- Top floating Omnibox bar and action controls (Google Maps command strip) -->
					<div v-show="pane === 'mapa'" class="territorio-topbar">
						<OmniboxControl
							:modelValue="omniboxQuery"
							:assets="liveFiltered"
							:subcategories="subcategories"
							:places="places"
							:placesPending="placesPending"
							:osm="osm"
							:canAskOsm="osmSearch"
							@update:modelValue="onOmniboxInput"
							@selectAsset="onSelectAsset"
							@searchOsm="searchOsm"
							@selectOsm="goToOsmResult">
							<MenuButton />
						</OmniboxControl>

						<!-- Rare actions, out of the way (#311). -->
						<NcActions menuName="Más" variant="secondary">
							<NcActionButton @click="importing = true">
								<template #icon>
									<NcIconSvgWrapper :path="mdiImport" />
								</template>
								Importar
							</NcActionButton>
							<NcActionButton @click="exporting = true">
								<template #icon>
									<NcIconSvgWrapper :path="mdiExport" />
								</template>
								Exportar
							</NcActionButton>
							<NcActionButton @click="printing = true">
								<template #icon>
									<NcIconSvgWrapper :path="mdiPrinter" />
								</template>
								Imprimir
							</NcActionButton>
						</NcActions>

						<div class="territorio-topbar__actions">
							<!-- «Agregar ▾»: «Lugar» places a new Place (#315), «Línea» and «Área» draw a Route or a Zone (#319).
							     «Lugar aquí» is a phone's alone (#325): it drops the Place at the device's
							     own position, so the map under a thumb is the thing being read. -->
							<NcActions
								ref="addMenu"
								menuName="Agregar"
								variant="primary"
								forceMenu
								@close="focusAddMenu">
								<template #icon>
									<NcIconSvgWrapper :path="mdiPlus" />
								</template>
								<NcActionButton closeAfterClick @click="startNew">
									Lugar
								</NcActionButton>
								<NcActionButton v-if="phone" closeAfterClick @click="placeHere">
									Lugar aquí
								</NcActionButton>
								<NcActionButton closeAfterClick @click="startDrawing('Line')">
									Línea
								</NcActionButton>
								<NcActionButton closeAfterClick @click="startDrawing('Polygon')">
									Área
								</NcActionButton>
							</NcActions>
							<div v-if="mapMode === 'placing'" class="territorio-placing">
								<span class="territorio-placing__line" role="status">Haz clic en el mapa para ubicar el lugar.</span>
								<NcButton variant="tertiary" @click="leaveMapMode">
									Cancelar
								</NcButton>
							</div>
							<div v-if="mapMode === 'drawing'" class="territorio-drawing">
								<span class="territorio-drawing__line" role="status">{{ drawingLine(measured, drawTool) }}</span>
								<NcButton variant="tertiary" :disabled="drawnPoints === 0" @click="$refs.mapComponent.undoPoint()">
									Deshacer último punto
								</NcButton>
								<NcButton variant="tertiary" :disabled="drawnPoints < pointsNeeded(drawTool)" @click="$refs.mapComponent.finishDrawing()">
									Terminar
								</NcButton>
								<NcButton variant="tertiary" @click="setMapMode(null)">
									Cancelar
								</NcButton>
							</div>
							<div class="territorio-measure">
								<template v-if="mapMode === 'measuring'">
									<span class="territorio-measure__line" role="status">{{ measureLine(measured) }}</span>
									<NcButton variant="tertiary" @click="setMapMode(null)">
										Cancelar
									</NcButton>
								</template>
								<NcButton v-else variant="tertiary" @click="setMapMode('measuring')">
									<template #icon>
										<NcIconSvgWrapper :path="mdiRuler" />
									</template>
									Medir
								</NcButton>
							</div>
						</div>
					</div>

					<!-- «Imprimir»'s header (#323): only paper shows it, above the map. -->
					<header v-if="printing" class="territorio-print territorio-print__header">
						<h1 class="territorio-print__title">
							{{ print.title }}
						</h1>
						<p class="territorio-print__establishment" :data-theming-name="themingName" />
					</header>

					<!-- 100% Canvas Map -->
					<!--
						v-show, not v-if: tearing the Leaflet map down and rebuilding it on
						every switch would throw away the viewport the user had panned to.
						The ResizeObserver inside it re-measures when it comes back.

						The map only ever shows what is live. Retired records are browsable
						in the list so they can be restored, never drawn.
					-->
					<div v-show="pane === 'mapa'" class="territorio-map-container">
						<TerritorioMap
							ref="mapComponent"
							:class="{ 'territorio-map--sheet': phone && draft !== null }"
							:features="drawnFeatures"
							:taxonomy="taxonomy"
							:selectedId="selectedId"
							:draftGeometry="draftGeometry"
							:draftEditable="draftEditable"
							:draftPin="draftPin"
							:draftColour="draft?.colour ?? null"
							:draftSubcategoryId="draft?.subcategoryId ?? null"
							:draftName="draft?.name ?? ''"
							:mode="mapMode"
							:drawTool="drawTool"
							:movingId="mapMode === 'moving' ? movingId : null"
							:found="found"
							@mapClick="placeDraft"
							@select="selectOnMap"
							@move="dropPlace"
							@draw="startDrawn"
							@reshape="reshapeDraft"
							@measure="measured = $event"
							@extent="extent = $event"
							@closeFound="found = null"
							@addFound="addFound">
							<template #default="{ map }">
								<CapasControl
									:map="map"
									:taxonomy="taxonomy"
									:filter="filter"
									:features="mapFeatures"
									@toggleCategory="onToggleCategory"
									@toggleDivision="onToggleSubcategory"
									@editCategories="showTaxonomyDrawer = true" />
							</template>
						</TerritorioMap>
						<div v-if="printing" class="territorio-print territorio-print__north">
							<NcIconSvgWrapper :path="mdiNavigation" />
							N
						</div>
					</div>

					<!-- «Imprimir»'s footer: the legend of what «Capas» shows, and the date. -->
					<footer v-if="printing" class="territorio-print territorio-print__footer">
						<ul class="territorio-print__legend">
							<li v-for="(entry, index) in printLegend" :key="index">
								<span class="territorio-print__swatch" :style="{ background: entry.colour }" />
								{{ entry.label }}
							</li>
						</ul>
						<p class="territorio-print__date">
							{{ printDate() }}
						</p>
					</footer>

					<!-- Slide-over Taxonomy Drawer (replacing old permanent column) -->
					<TaxonomyDrawer
						v-if="showTaxonomyDrawer"
						:taxonomy="taxonomy"
						:error="taxonomyError"
						:notice="taxonomyNotice"
						@close="closeTaxonomyDrawer"
						@clearTaxonomyMessage="clearTaxonomyMessage"
						@rename="rename"
						@chooseGlyph="chooseGlyph"
						@addCategory="addCategory"
						@addSubcategory="addSubcategory"
						@remove="removeFromTaxonomy" />

					<!-- Full-screen Views for Other Panes -->
					<!--
						v-if, like Análisis and the queue beside it, and NOT the map's
						v-show. The Tabla's column checkboxes are labelled «Nombre»,
						«Teléfono», «Correo» — the record form's own words — so a pane left
						mounted behind the map would put two controls with one accessible
						name in the page at once, and a screen reader would read the record's
						name field and a column switch as the same thing. What survives the
						rebuild is `tabla` below, which is where it belongs anyway.

						Every live record, and none of Mapa's narrowings: the Tabla keeps
						its own search, Sector list and selection from Análisis.
					-->
					<div v-if="pane === 'tabla'" class="territorio-fullscreen-view">
						<TablaView
							v-model:view="tabla"
							:features="features"
							:selection="tablaSelection"
							:taxonomy="taxonomy"
							:divisions="divisions"
							:selectedId="selectedId"
							@select="selectAndPan" />
					</div>

					<div v-if="pane === 'analisis'" class="territorio-fullscreen-view territorio-fullscreen-view--analysis">
						<AnalysisView
							v-model:filter="analysisFilter"
							:inventory="inventory"
							:summary="analysisCounts"
							@showMap="showAnalysisOnMap"
							@showTabla="showAnalysisInTabla"
							@editSector="editFromCard" />
					</div>
				</div>
			</ErrorBoundary>
		</NcAppContent>

		<!-- «Imprimir»'s form (#323), over an open record, which it leaves as it was. -->
		<NcAppSidebar v-if="printing" name="Imprimir" @close="printing = false">
			<PrintForm v-model="print" @print="printSheet" />
		</NcAppSidebar>

		<!-- Record details and forms (#314): Detalles, and Historial once the record exists. -->
		<NcAppSidebar
			v-else-if="draft !== null"
			ref="sidebar"
			v-model:active="sidebarTab"
			:name="draft.name"
			:subname="draft.id === null ? '' : subcategories.get(draft.subcategoryId)?.label ?? ''"
			@close="closeDraft">
			<template v-if="draft.id !== null" #tertiary-actions>
				<FeatureMark
					class="territorio-card__mark"
					:feature="draft"
					:subcategories="subcategories"
					:size="30" />
			</template>
			<!-- None for a Unidad Vecinal: the clinic reads it from the cadastre (#303). -->
			<template v-if="draft.id !== null && !editing && !selectedIsRetired && !isUnidadVecinal(draft)" #description>
				<div class="territorio-card__actions">
					<NcButton variant="primary" @click="setEditing(true)">
						<template #icon>
							<NcIconSvgWrapper :path="mdiPencilOutline" />
						</template>
						Editar
					</NcButton>
					<NcButton v-if="movable" @click="startMoving">
						<template #icon>
							<NcIconSvgWrapper :path="mdiCursorMove" />
						</template>
						Mover
					</NcButton>
					<!-- One click, no confirm step: «Deshacer» on the toast brings the record back (ADR-0005, #316). -->
					<NcButton class="territorio-card__retire" variant="tertiary" @click="retire(draft.id)">
						<template #icon>
							<NcIconSvgWrapper :path="mdiTrashCanOutline" />
						</template>
						Retirar
					</NcButton>
				</div>
			</template>
			<!--
				The second boundary (L0-02). FeatureDetail draws geometry-derived
				drafts, and a render error there would blank the whole page. Around
				the sidebar only: the map and the navigation stay up for a crashed record.
			-->
			<ErrorBoundary>
				<NcAppSidebarTab id="detalles" name="Detalles" :order="0">
					<template #icon>
						<NcIconSvgWrapper :path="mdiInformationOutline" />
					</template>
					<FeatureDetail
						:draft="draft"
						:gpsNote="gpsNote"
						:editing="editing"
						:taxonomy="taxonomy"
						:divisions="divisions"
						:saving="saving"
						:error="error"
						:lastChange="historyFailed ? null : history[0]"
						@update:editing="setEditing"
						@save="save" />
				</NcAppSidebarTab>
				<NcAppSidebarTab
					v-if="draft.id !== null"
					id="historial"
					name="Historial"
					:order="1">
					<template #icon>
						<NcIconSvgWrapper :path="mdiHistory" />
					</template>
					<FeatureHistory
						:entries="history"
						:taxonomy="taxonomy"
						:divisions="divisions"
						:failed="historyFailed"
						@retry="loadHistory(selectedId)" />
				</NcAppSidebarTab>
			</ErrorBoundary>
		</NcAppSidebar>

		<ImportDialog v-if="importing" @close="importing = false" @imported="poll" />

		<!--
			Given the ids on screen, not a filter. The View is personal (CONTEXT.md)
			and lives in this browser, so what a person is looking at is something
			only this component knows — asking the server to reconstruct it would be
			a second implementation of "the filtered set", able to disagree with the
			one the person can see.
		-->
		<ExportDialog
			v-if="exporting"
			:ids="exportableIds"
			:scope="exportScope"
			@close="exporting = false" />
	</NcContent>
</template>

<script>
import { mdiChartBar, mdiCursorMove, mdiExport, mdiHistory, mdiImport, mdiInformationOutline, mdiMapOutline, mdiNavigation, mdiPencilOutline, mdiPlus, mdiPrinter, mdiRuler, mdiTable, mdiTrashCanOutline } from '@mdi/js'
import axios from '@nextcloud/axios'
import { showError, showUndo } from '@nextcloud/dialogs/toast'
import { emit } from '@nextcloud/event-bus'
import { loadState } from '@nextcloud/initial-state'
import { generateUrl } from '@nextcloud/router'
import { useIsSmallMobile } from '@nextcloud/vue/composables/useIsMobile'
import NcActionButton from '@nextcloud/vue/components/NcActionButton'
import NcActions from '@nextcloud/vue/components/NcActions'
import NcAppContent from '@nextcloud/vue/components/NcAppContent'
import NcAppNavigation from '@nextcloud/vue/components/NcAppNavigation'
import NcAppNavigationItem from '@nextcloud/vue/components/NcAppNavigationItem'
import NcAppNavigationList from '@nextcloud/vue/components/NcAppNavigationList'
import NcAppSidebar from '@nextcloud/vue/components/NcAppSidebar'
import NcAppSidebarTab from '@nextcloud/vue/components/NcAppSidebarTab'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcContent from '@nextcloud/vue/components/NcContent'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import NcNoteCard from '@nextcloud/vue/components/NcNoteCard'
import AnalysisView from './components/AnalysisView.vue'
import CapasControl from './components/CapasControl.vue'
import ErrorBoundary from './components/ErrorBoundary.vue'
import ExportDialog from './components/ExportDialog.vue'
import FeatureDetail from './components/FeatureDetail.vue'
import FeatureHistory from './components/FeatureHistory.vue'
import FeatureList from './components/FeatureList.vue'
import FeatureMark from './components/FeatureMark.vue'
import ImportDialog from './components/ImportDialog.vue'
import MenuButton from './components/MenuButton.vue'
import OmniboxControl from './components/OmniboxControl.vue'
import PrintForm from './components/PrintForm.vue'
import TablaView from './components/TablaView.vue'
import TaxonomyDrawer from './components/TaxonomyDrawer.vue'
import TerritorioMap from './components/TerritorioMap.vue'
import { analysisChips, analysisMapFeatures, emptyAnalysisFilter, filterInventory, inventoryFor } from './analytics.js'
import { messageFrom, safeError, warnError } from './api.js'
import { osmResult, viewTargetOf } from './assets.js'
import { mergeInto } from './composables/useChanges.js'
import { blankDraft, draftFrom, draftFromOsm, payload, placeGeometry } from './draft.js'
import {
	countsFor,
	emptyFilter,
	featureById,
	filterFeatures,
	forgetRemoved,
	isCategoryVisible,
	isSubcategoryVisible,
	toggleCategory,
	toggleSubcategory,
} from './filters.js'
import { drawingLine, measureLine, pointsNeeded } from './measure.js'
import {
	boundsOfRecords,
	categoryColour,
	DEFAULT_SECTOR_COLOUR,
	defaultSubcategoryId,
	divisionsOf,
	indexSubcategories,
	isUnidadVecinalSubcategory,
	treeOf,
} from './taxonomy.js'

/**
 * ADR-0002: seconds of latency is fine for territorial editing, and this instance
 * has no push backend. Five seconds at twenty open maps is four requests a second,
 * most of them answered by one indexed read.
 */
const POLL_INTERVAL_MS = 5000

// While typing, the Place search is asked from this many letters, once no key has come for this long.
const TYPED_LETTERS = 3
const TYPING_REST_MS = 250

/** The views the navigation switches between: `pane`'s values, in the order shown. */
const PANES = [
	{ id: 'mapa', name: 'Mapa', icon: mdiMapOutline },
	{ id: 'tabla', name: 'Tabla', icon: mdiTable },
	{ id: 'analisis', name: 'Análisis', icon: mdiChartBar },
]

/**
 * `/categories/{slug}` or `/categories/{slug}/subcategories/{slug}` — the two ids every taxonomy write addresses.
 *
 * @param categorySlug
 * @param subcategorySlug
 */
function categoryUrl(categorySlug, subcategorySlug = null) {
	const category = `/apps/territorio/categories/${encodeURIComponent(categorySlug)}`
	return subcategorySlug === null
		? category
		: `${category}/subcategories/${encodeURIComponent(subcategorySlug)}`
}

export default {
	name: 'App',

	components: {
		AnalysisView,
		CapasControl,
		ErrorBoundary,
		ExportDialog,
		FeatureDetail,
		FeatureHistory,
		FeatureList,
		FeatureMark,
		ImportDialog,
		MenuButton,
		PrintForm,
		TablaView,
		NcActionButton,
		NcActions,
		NcAppContent,
		NcAppNavigation,
		NcAppNavigationItem,
		NcAppNavigationList,
		NcAppSidebar,
		NcAppSidebarTab,
		NcButton,
		NcContent,
		NcIconSvgWrapper,
		NcNoteCard,
		OmniboxControl,
		TaxonomyDrawer,
		TerritorioMap,
	},

	setup() {
		// A phone (#324): below Nextcloud's small-mobile breakpoint.
		return { PANES, drawingLine, measureLine, pointsNeeded, mdiCursorMove, mdiExport, mdiHistory, mdiImport, mdiInformationOutline, mdiNavigation, mdiPencilOutline, mdiPlus, mdiPrinter, mdiRuler, mdiTrashCanOutline, phone: useIsSmallMobile() }
	},

	data() {
		return {
			taxonomy: loadState('territorio', 'taxonomy'),
			features: loadState('territorio', 'features'),
			revision: loadState('territorio', 'revision'),
			/** Whether the search in OpenStreetMap is on: an administrator can switch it off. */
			osmSearch: loadState('territorio', 'osmSearch'),
			/** Whether there is a Place search to ask while typing. */
			placeSearch: loadState('territorio', 'placeSearch'),
			retiredFeatures: [],
			// The View is personal (CONTEXT.md): this never leaves the browser and
			// changing it changes nothing for anyone else.
			filter: emptyFilter(),
			analysisFilter: emptyAnalysisFilter(),
			mapAnalysisFilter: null,
			// What the map shows, for the list of the Features in view (#313).
			extent: null,
			// Which pane fills the main area. Named `pane`, not `view`, because
			// View is the glossary's word for the whole personal on-screen state —
			// of which this is one part, alongside the filter above.
			pane: 'mapa',
			// What the search box shows. Typing there offers matches and narrows nothing.
			omniboxQuery: '',
			// The streets and places the Place search found for it, or for the text before while its answer comes.
			places: [],
			// Whether that answer has yet to come, from the moment the text changes.
			placesPending: false,
			// What asking OpenStreetMap for it came to, for the search box to show; null until asked.
			osm: null,
			// The OpenStreetMap result gone to, which is in no Registry; null for none.
			found: null,
			showTaxonomyDrawer: false,
			// The map's one mode: 'placing', 'drawing', 'measuring', 'moving' or null for none (#309).
			// Set through setMapMode() alone; the map arms and disarms what each mode draws.
			mapMode: null,
			// The Place whose pin «Mover» lets drag; read only in 'moving' (#317).
			movingId: null,
			// How many moves each Place has had, by id: moveTo drops an answer a newer move overtook (#317).
			moves: {},
			// The Places whose move is in flight. While one is, poll() skips the
			// feed's copy of it: that copy is the stored state the move started from,
			// which this browser moved past optimistically, and re-delivering it would
			// revert the pin mid-move and redraw it as one «Mover» never armed (#359).
			// The move's own answer settles the record either way.
			movesInFlight: new Set(),
			// «Medir»'s or the drawing's GeoJSON, null before its first click (#322, #319).
			measured: null,
			drawTool: 'Line',
			// The Tabla's own View — which columns it draws, in what order (#105), and
			// its own search and Sector (#469), and the Análisis filter whose places it was
			// handed, null for none (#475). Here and not in the component for the
			// reason the filter is here: the View is personal (CONTEXT.md) and lives in
			// this browser, and the pane itself is rebuilt on every switch. HIDDEN
			// columns rather than shown ones, filters.js's rule: a column added to
			// COLUMNS is absent from the set, so it appears on its own.
			tabla: { hidden: new Set(), key: 'name', ascending: true, query: '', sectorId: '', analysisFilter: null },
			exporting: false,
			importing: false,
			printing: false,
			print: { title: '', paper: 'letter', orientation: 'landscape' },
			// What «Imprimir» prints where no suite names the centre (`.territorio-print__establishment`).
			themingName: window.OC.theme.name,
			history: [],
			// The open sidebar tab: every other record opens on Detalles.
			sidebarTab: 'detalles',
			selectedId: null,
			draft: null,
			// The record form's edit mode, here because `waitingPlace` (#194) and
			// `draftEditable` (#195) read it. A new record (id null) is editable
			// without it.
			editing: false,
			saving: false,
			error: '',
			// The one line a GPS-dropped Place's form shows (#325): the accuracy and
			// the Exactitud it earned. Cleared wherever `error` is, the same lifetime.
			gpsNote: '',
			// Separate from `error`: that one renders above the views and only
			// while no record is open, and the Capas panel — where a rename or an
			// add is refused — is the taxonomy drawer, open on its own terms.
			taxonomyError: '',
			// Not an error, and it must not read as one (ADR-0017): what a
			// Category on the neutral means, said once, where it was added.
			taxonomyNotice: '',
			pollTimer: null,
			pollFailed: false,
			// A read that can fail while its surface stays up: a failed load is not
			// an empty list (L1-28), so the surface says it could not load and offers
			// Reintentar, rather than claiming nothing is there.
			historyFailed: false,
		}
	},

	computed: {
		inventory() {
			return inventoryFor(this.features, this.taxonomy)
		},

		analysisFiltered() {
			return filterInventory(this.inventory, this.analysisFilter)
		},

		analysisCounts() {
			return countsFor(this.analysisFiltered, this.inventory.categories)
		},

		/** «Imprimir»'s legend: each territorial division and Category «Capas» shows, in its order, in its colour. */
		printLegend() {
			const divisions = divisionsOf(this.taxonomy)
				.filter((division) => isSubcategoryVisible(this.filter, division.id))
				.map(({ label }) => ({ label, colour: DEFAULT_SECTOR_COLOUR }))
			const categories = treeOf(this.taxonomy)
				.filter((category) => isCategoryVisible(this.filter, category))
				.map((category) => ({ label: category.label, colour: categoryColour(category) }))

			return [...divisions, ...categories]
		},

		// An explicit transfer copies Analytics criteria; later changes in either View stay independent.
		mapFeatures() {
			return this.mapAnalysisFilter ? analysisMapFeatures(this.inventory, this.mapAnalysisFilter) : this.features
		},

		/** What «Ver en la tabla» brought, without the «Dentro de» Zone Mapa draws; null for none. */
		tablaSelection() {
			return this.tabla.analysisFilter && filterInventory(this.inventory, this.tabla.analysisFilter)
		},

		/**
		 * What the map and the list draw and the search box looks through.
		 * What is typed in the search box narrows none of them.
		 */
		liveFiltered() {
			return filterFeatures(this.mapFeatures, this.filter)
		},

		/**
		 * What the map draws: `liveFiltered`, and the open record when Mapa hides it, since
		 * the Tabla opens those too. A Place in «Mover» stays, its card closed on a phone (#475).
		 */
		drawnFeatures() {
			const kept = [this.selectedId, this.mapMode === 'moving' ? this.movingId : null]
			const shown = new Set(this.liveFiltered.map((feature) => feature.id))
			return [...this.liveFiltered, ...this.features.filter(({ id }) => kept.includes(id) && !shown.has(id))]
		},

		/**
		 * The Subcategory index the search box needs: it matches against
		 * "Category · Subcategory".
		 *
		 * The components that draw labels and swatches derive their own from the
		 * same `taxonomy` prop. That is not a second source of truth — the taxonomy
		 * is the source, and `indexSubcategories` is a pure reading of it.
		 */
		subcategories() {
			return indexSubcategories(this.taxonomy)
		},

		/**
		 * What an export would carry: the live filtered set, without a hidden record
		 * the map draws while it is open or the «Dentro de» Zone it draws around the
		 * places Análisis counted.
		 *
		 * No retired filter is needed: the set derives from `features`,
		 * and `mergeInto` moves a record out of `features` the moment it is
		 * retired, so the set updates on its own. The server refuses retired ids
		 * anyway (`FeatureMapper::findByIds`, ADR-0005).
		 */
		exportableIds() {
			const places = this.mapAnalysisFilter ? filterInventory(this.inventory, this.mapAnalysisFilter) : this.features
			return filterFeatures(places, this.filter).map((feature) => feature.id)
		},

		/**
		 * How the screen was narrowed, as a sentence for the export log (ADR-0006).
		 *
		 * Written here because this is where the filter lives, and written as
		 * words because an administrator reading the report months later needs to
		 * know what left the building, not to reconstruct a filter object.
		 */
		exportScope() {
			const said = this.mapAnalysisFilter ? ['selección de Análisis', ...analysisChips(this.inventory, this.mapAnalysisFilter).map((chip) => chip.label)] : []
			if (this.filter.sectorId) {
				const sector = this.divisions.find((division) => division.id === Number(this.filter.sectorId))
				said.push(`sector: ${sector?.name ?? this.filter.sectorId}`)
			}
			if (this.filter.hidden.size > 0) {
				said.push('con capas filtradas')
			}

			return said.length === 0 ? 'todo el Registro' : said.join(', ')
		},

		/**
		 * Whether the open record is one of the retired ones — what tells its
		 * card not to offer to retire it again. Membership is the whole question.
		 */
		selectedIsRetired() {
			return this.retiredFeatures.some((feature) => feature.id === this.selectedId)
		},

		/** Whether the open record is a Place the map draws: «Mover» drags its pin. */
		movable() {
			return this.drawnFeatures.some((feature) => feature.id === this.selectedId && feature.geometry?.type === 'Point')
		},

		/**
		 * The Sectores and Unidades Vecinales the app holds, so the sidebar can turn
		 * a stored assignment id into the name somebody would recognise. Named
		 * `divisions`, matching taxonomy.js's `divisionsOf` vocabulary (L1-33) —
		 * «boundary» names the /boundaries resource alone.
		 */
		divisions() {
			const ids = new Set(divisionsOf(this.taxonomy).map((division) => division.id))

			return this.features.filter((feature) => ids.has(feature.subcategoryId))
		},

		/** The points of the drawing under way. */
		drawnPoints() {
			return this.measured?.geometry.coordinates.length ?? 0
		},

		/** The shape the map draws as the draft — a Sector being drawn, shown or adjusted. */
		draftGeometry() {
			return this.draft?.geometry ?? null
		},

		/**
		 * Whether the map lets the draft's shape be reshaped (#195). A new record
		 * is editable without «Editar»; the map has no other way to know.
		 */
		draftEditable() {
			return this.draft !== null && (this.editing || this.draft.id === null)
		},

		/**
		 * The Place draft waiting for its coordinate, or null. Each new one enters
		 * placing, where the next click on the map belongs to the draft rather
		 * than to whatever it lands on — a Sector or a Unidad Vecinal would
		 * otherwise take it to select themselves.
		 *
		 * A Place's draft is waiting for its coordinate while its form is
		 * editable — new, or after «Editar» (#194).
		 */
		waitingPlace() {
			const waiting = this.draft !== null && this.draft.geometry === null
				&& (this.draft.id === null || this.editing)
			return waiting ? this.draft : null
		},

		/** The new Place's geometry while it is placed, for the map's draggable pin (#315). */
		draftPin() {
			const placing = this.mapMode === 'placing' && this.waitingPlace?.id === null
			return placing ? placeGeometry(this.waitingPlace) : null
		},
	},

	watch: {
		// Another text is another question: the answer shown, and one still on its way, are dropped.
		omniboxQuery(query) {
			if (query.trim() === '') {
				this.found = null
			}
			this.searchPlaces()
		},

		// Opening another record, creating one (null to N) or closing clears edit
		// mode. Reopening the same record goes through select(), which clears it
		// itself («Cancelar», #195), as save() does.
		'draft.id': function() {
			this.editing = false
			this.sidebarTab = 'detalles'
		},

		// By identity: a draft that Esc or a draw took out of placing stays out.
		waitingPlace(place) {
			if (place !== null) {
				this.setMapMode('placing')
			} else if (this.mapMode === 'placing') {
				this.setMapMode(null)
			}
		},
	},

	mounted() {
		this.startPolling()
		document.addEventListener('visibilitychange', this.onVisibilityChange)
		document.addEventListener('keydown', this.leaveMapModeOnEscape)
	},

	beforeUnmount() {
		this.stopPolling()
		clearTimeout(this.typingTimer)
		this.typed?.abort()
		document.removeEventListener('visibilitychange', this.onVisibilityChange)
		document.removeEventListener('keydown', this.leaveMapModeOnEscape)
	},

	methods: {
		// Where a pick leaves the navigation: open beside the map, or closed on a phone,
		// where it lies over the map and the views (#324). NcAppNavigation keeps its open
		// state to itself and listens on the event bus.
		settleNavigation() {
			emit('toggle-navigation', { open: !this.phone })
		},

		resetFilter() {
			this.filter = emptyFilter()
			this.omniboxQuery = ''
			this.mapAnalysisFilter = null
		},

		setMapSector(sectorId) {
			this.filter = { ...this.filter, sectorId }
		},

		async showAnalysisOnMap() {
			this.resetFilter()
			this.mapAnalysisFilter = { ...this.analysisFilter }
			this.closeDraft()
			this.settleNavigation()
			this.pane = 'mapa'
			await this.$nextTick()
			this.$refs.mapComponent?.fitStreetBounds(boundsOfRecords(this.liveFiltered))
		},

		showAnalysisInTabla() {
			this.tabla = { ...this.tabla, query: '', sectorId: '', analysisFilter: { ...this.analysisFilter } }
			this.pane = 'tabla'
		},

		clearAnalysisSelection() {
			this.resetFilter()
		},

		onToggleCategory(category) {
			this.filter = toggleCategory(this.filter, category)
		},

		onToggleSubcategory(subcategoryId) {
			this.filter = toggleSubcategory(this.filter, subcategoryId)
		},

		closeTaxonomyDrawer() {
			this.showTaxonomyDrawer = false
			this.clearTaxonomyMessage()
		},

		onOmniboxInput(query) {
			this.omniboxQuery = query
		},

		onSelectAsset(result) {
			this.selectAndPan(result.id)
		},

		/**
		 * Ask the centre's own Place search for what the search box holds, once typing rests. A newer
		 * text drops the answer on its way, and OpenStreetMap's own. A failure leaves no rows and says nothing.
		 */
		searchPlaces() {
			this.osm = null
			clearTimeout(this.typingTimer)
			this.typed?.abort()
			const text = this.omniboxQuery.trim()
			if (!this.placeSearch || text.length < TYPED_LETTERS) {
				this.places = []
				this.placesPending = false
				return
			}
			this.placesPending = true
			this.typed = new AbortController()
			const { signal } = this.typed
			this.typingTimer = setTimeout(async () => {
				let rows = []
				try {
					const { data } = await axios.post(generateUrl('/apps/territorio/place-search'), { text, ...this.extent }, { signal })
					rows = data.rows.map((row) => osmResult(row, this.subcategories))
				} catch (exception) {
					if (signal.aborted) {
						return
					}
					warnError('asking the Place search failed', exception)
				}
				this.places = rows
				this.placesPending = false
			}, TYPING_REST_MS)
		},

		/**
		 * Ask OpenStreetMap, through the server (ADR-0004), for what the search box holds. Only a person who chooses
		 * that gets here. The answer is dropped when a newer one, or none, took its place.
		 */
		async searchOsm() {
			this.found = null
			this.osm = { state: 'waiting', rows: [] }
			const asked = this.osm
			let answer = { state: 'failed', rows: [] }
			try {
				const { data } = await axios.post(
					generateUrl('/apps/territorio/osm-search'),
					{ text: this.omniboxQuery.trim(), ...this.extent },
				)
				// What was found before a failure is listed with it.
				answer = { state: data.failed ? 'failed' : 'answered', rows: data.rows.map((row) => osmResult(row, this.subcategories)) }
			} catch (exception) {
				warnError('asking OpenStreetMap failed', exception)
			}
			if (this.osm === asked) {
				this.osm = answer
			}
		},

		/**
		 * Show an OpenStreetMap result: a street marked, a place under a pin and a card of its own.
		 *
		 * The mark of a street found while typing starts with its row's line, and the whole one takes its place
		 * when the Place search gives it. That answer is dropped when something else, or nothing, is shown by then.
		 *
		 * @param {object} result one of `places` or `osm.rows`
		 */
		async goToOsmResult(result) {
			this.found = result
			if (!result.street) {
				this.$refs.mapComponent.panToLocation(result.lat, result.lon)
				return
			}
			const asked = this.found
			const { name, city, bounds } = result
			// The area on screen, before the map moves to the street.
			const question = { text: name, city, bounds, ...this.extent }
			this.$refs.mapComponent.fitStreetBounds(bounds)
			if (this.osm !== null) {
				return
			}
			try {
				const { data } = await axios.post(generateUrl('/apps/territorio/place-search/street'), question)
				if (this.found === asked && data.row !== null) {
					this.found = osmResult(data.row, this.subcategories)
					this.$refs.mapComponent.fitStreetBounds(data.row.bounds)
				}
			} catch (exception) {
				warnError('asking the Place search for a whole street failed', exception)
			}
		},

		/** «Agregar al mapa»: the new Place's form, filled in with the place found. Nothing is saved before «Guardar». */
		addFound() {
			const place = this.found
			this.startNew()
			this.draft = draftFromOsm(place)
			this.found = null
		},

		startPolling() {
			if (this.pollTimer === null && !document.hidden) {
				this.pollTimer = setInterval(this.poll, POLL_INTERVAL_MS)
			}
		},

		stopPolling() {
			clearInterval(this.pollTimer)
			this.pollTimer = null
		},

		/**
		 * A hidden tab costs the server the same as a visible one and shows the
		 * user nothing, so it stops entirely — and catches up in one request when
		 * it comes back, rather than waiting out the interval.
		 */
		onVisibilityChange() {
			if (document.hidden) {
				this.stopPolling()
				return
			}
			this.poll()
			this.startPolling()
		},

		/**
		 * Ask what has changed since our cursor and merge it (ADR-0002).
		 *
		 * Deliberately does not touch an open draft: someone half-way through
		 * typing an address must not have it replaced under them by a colleague's
		 * save. The list and the map update; the form the user is holding does not.
		 */
		async poll() {
			// Not awaited by the timer, so a slow response can land after a later
			// one and move the cursor backwards. Harmless: the only consequence is
			// that a record arrives twice, and mergeFeature is idempotent.
			try {
				const { data } = await axios.get(
					generateUrl('/apps/territorio/changes'),
					{ params: { since: this.revision } },
				)
				this.revision = data.revision
				data.features.forEach((incoming) => {
					// A record whose move is in flight: the feed's copy is the stored state
					// the move started from, and re-delivering it would revert the pin
					// mid-move — the redraw leaves a pin «Mover» never armed, and the drag
					// dies with no PUT (#359). The move's own answer settles the record;
					// anything a colleague stored meanwhile is last-writer-wins either
					// way, the same as before the skip.
					if (!this.movesInFlight.has(incoming.id)) {
						this.mergeFeature(incoming)
					}
				})
				this.pollFailed = false
			} catch (exception) {
				// One line per outage, not one every five seconds — a clinic that
				// loses its connection for an hour would otherwise fill the console.
				if (!this.pollFailed) {
					this.pollFailed = true
					warnError('change polling failed, will keep trying', exception)
				}
			}
		},

		/**
		 * Apply one record from the change feed to whichever list it belongs in.
		 * The decision core is `mergeInto` (useChanges.js, L1-31) — vitest-reachable;
		 * `this` supplies the three fields it reads: features, retiredFeatures,
		 * selectedId.
		 *
		 * @param incoming
		 */
		mergeFeature(incoming) {
			const { features, retiredFeatures, closeOpen } = mergeInto(this, incoming)
			this.features = features
			this.retiredFeatures = retiredFeatures
			if (closeOpen) {
				this.closeDraft()
			}
		},

		/**
		 * Show a record's card or a new record's form in the sidebar, which «Imprimir» leaves.
		 *
		 * @param {object|null} draft the record's draft, or null when the Registry has none
		 */
		openDraft(draft) {
			this.draft = draft
			this.printing = false
		},

		select(id) {
			this.selectedId = id
			this.found = null
			const feature = featureById(this.features, this.retiredFeatures, id)
			this.openDraft(feature === undefined ? null : draftFrom(feature))
			this.editing = false
			this.error = ''
			this.gpsNote = ''
			this.history = []
			this.historyFailed = false
			if (feature !== undefined) {
				this.loadHistory(id)
			}
		},

		/**
		 * A click or Enter on a record of the map. An open form stays: what it holds is not saved yet (#516).
		 *
		 * @param {number} id the record's id
		 */
		selectOnMap(id) {
			if (!this.draftEditable) {
				this.select(id)
			}
		},

		/**
		 * «Editar» and «Cancelar» on the record form (#195). False can only mean
		 * «Cancelar», because App clears the flag on every other path, so it
		 * reopens the stored record the way the list does: select() rebuilds the
		 * draft from the Registry, clears the error and reloads history. A new
		 * record is not stored, so select() drops its draft and closes the form.
		 *
		 * @param editing
		 */
		setEditing(editing) {
			if (editing) {
				this.editing = true
			} else {
				this.select(this.selectedId)
			}
		},

		/**
		 * Análisis's «Agregar» (#473): open the record, then its form. The draft.id
		 * watcher clears edit mode when another record opens, so the flag is set once
		 * that watcher has run.
		 *
		 * @param {number} id the Feature to edit
		 */
		async editFromCard(id) {
			this.select(id)
			await this.$nextTick()
			this.editing = true
		},

		async selectAndPan(id) {
			this.select(id)
			this.settleNavigation()
			// From the Tabla the record opens in the navigation
			// and the map is hidden (`v-show`) at zero size, where Leaflet cannot
			// compute a view. Back to the map first, and move it once it is laid out.
			if (this.pane !== 'mapa') {
				this.pane = 'mapa'
				await this.$nextTick()
			}
			this.panToFeature(id)
		},

		/**
		 * Bring a stored record into view: pan to a Place, fit a Zone or a Route.
		 * The map stays where it is when the record has no geometry or is not found.
		 *
		 * @param id
		 */
		panToFeature(id) {
			const feature = featureById(this.features, this.retiredFeatures, id)
			// A record has GeoJSON `geometry`, not `lat`/`lon`, and may have none:
			// then the map stays where it is.
			const target = viewTargetOf(feature?.geometry)
			const map = this.$refs.mapComponent
			if (target === null || !map) {
				return
			}
			if (target.kind === 'point') {
				map.panToLocation(target.lat, target.lon, 17)
			} else {
				map.fitStreetBounds(target.bounds)
			}
		},

		/**
		 * «Agregar ▾» → «Línea» or «Área» (#319).
		 *
		 * @param {string} tool the Geoman tool: 'Line' or 'Polygon'
		 */
		startDrawing(tool) {
			this.drawTool = tool
			this.setMapMode('drawing')
		},

		/**
		 * A finished drawing: the form, where the person files the Route or Zone under
		 * any Subcategory (#319).
		 *
		 * @param {object} geometry the drawn GeoJSON geometry
		 */
		startDrawn(geometry) {
			this.setMapMode(null)
			this.selectedId = null
			this.error = ''
			this.gpsNote = ''
			this.openDraft({ ...blankDraft(), subcategoryId: defaultSubcategoryId(this.taxonomy), geometry })
			this.settleNavigation()
		},

		/**
		 * Enter a map mode, or none with null (#309). The map arms and disarms what
		 * each mode draws.
		 *
		 * @param {string|null} mode 'placing', 'drawing', 'measuring', 'moving' or null
		 */
		setMapMode(mode) {
			this.mapMode = mode
		},

		/**
		 * Esc leaves whichever map mode is on (#309), except in a field of the
		 * record form, where it belongs to that field (#315). The sidebar itself
		 * takes focus when it opens, and Esc there still leaves.
		 *
		 * @param {KeyboardEvent} event the keydown
		 */
		leaveMapModeOnEscape(event) {
			const field = event.target.closest('input, textarea')
			const inForm = field !== null && (this.$refs.sidebar?.$el.contains(field) ?? false)
			if (event.key === 'Escape' && this.mapMode !== null && !inForm) {
				this.leaveMapMode()
			}
		},

		/**
		 * A chosen item keeps the focus while its menu closes, and the menu's popover
		 * stops Esc there before it reaches the document (#427): the focus goes to the
		 * menu's own button, outside the popover.
		 */
		focusAddMenu() {
			this.$refs.addMenu.$el.querySelector('button').focus()
		},

		/**
		 * Esc or the hint's «Cancelar»: leaving placing drops a new Place's draft,
		 * so nothing is created (#315); a saved one's «Editar» stays open.
		 */
		leaveMapMode() {
			if (this.mapMode === 'placing' && this.draft?.id === null) {
				this.closeDraft()
			}
			this.setMapMode(null)
		},

		async loadHistory(id) {
			this.historyFailed = false
			try {
				const { data } = await axios.get(generateUrl(`/apps/territorio/features/${id}/history`))
				// Ignore a response that arrived after the user moved on, or the
				// sidebar shows one record's details beside another's history.
				if (this.selectedId === id) {
					this.history = data
				}
			} catch (exception) {
				warnError('could not load the history', exception)
				if (this.selectedId === id) {
					this.historyFailed = true
				}
			}
		},

		/**
		 * Retiring keeps the record; it only leaves the live set (ADR-0005), and
		 * «Deshacer» on the toast restores it (#316).
		 *
		 * @param {number} id the record's id
		 */
		async retire(id) {
			try {
				const { data } = await axios.delete(generateUrl(`/apps/territorio/features/${id}`))
				this.mergeFeature(data)
				// OpenStreetMap may offer it again.
				this.searchPlaces()
				showUndo('Retirado', () => this.restore(id))
			} catch (exception) {
				showError(await messageFrom(exception, 'No se pudo retirar el registro.'))
			}
		},

		/**
		 * Rename a Category, or a Subcategory of one (#41).
		 *
		 * Addressed by slug: it is the identifier the label does not take with it
		 * when it moves, and the one every record is already filed under.
		 *
		 * The server answers with the whole Category tree and it is swapped in
		 * here, which is the "without a reload" criterion: the Capas panel, the
		 * Subcategoría picker, Análisis and the map's colours all read this one
		 * property, so they move together and none of them holds a second copy
		 * that can disagree.
		 *
		 * Nothing else is refetched. A rename does not advance the Revision
		 * cursor — see ADR-0002's Consequences — so a colleague's browser
		 * reads the new label on its next load.
		 *
		 * @param root0
		 * @param root0.categorySlug
		 * @param root0.subcategorySlug
		 * @param root0.label
		 */
		async rename({ categorySlug, subcategorySlug, label }) {
			await this.writeTree(
				'put',
				categoryUrl(categorySlug, subcategorySlug),
				{ label },
				'No se pudo renombrar. Revisa la conexión e inténtalo de nuevo.',
			)
		},

		/**
		 * The one door every taxonomy write goes through (L0-05).
		 *
		 * The whole tree comes back and is swapped in, which is what puts the
		 * change on the map pins, in the Datos list and in the Capas legend at
		 * once — all three read it out of this one property through
		 * `indexSubcategories()`, so none of them holds a copy that can disagree.
		 * Nothing else is refetched and the Revision cursor is not advanced (see
		 * ADR-0002's Consequences).
		 *
		 * A 422 carries a message naming what to fix — a rename's clash, a
		 * removal's refusal with how many records and where to see them
		 * (ADR-0016) — and `messageFrom` says it as is; anything else gets the
		 * caller's fallback, which must not pretend to know more.
		 *
		 * @param method
		 * @param url
		 * @param body
		 * @param fallback
		 * @return {?Array} the new tree, or null when the write was refused
		 */
		async writeTree(method, url, body, fallback) {
			try {
				const { data } = await axios[method](generateUrl(url), body)
				this.taxonomy = data
				this.clearTaxonomyMessage()
				return data
			} catch (exception) {
				this.taxonomyError = await messageFrom(exception, fallback)
				return null
			}
		},

		/**
		 * Choose the pictogram a Category is drawn with (#46).
		 *
		 * The same `PUT /categories/{slug}` a rename uses, carrying `glyph` and no
		 * `label`: both edit the Category, and the server acts on the key that is
		 * actually in the body. An empty `glyph` clears the choice.
		 *
		 * The whole tree comes back and is swapped in exactly as a rename's is,
		 * which is what puts the new mark on the map pin, in the Datos list and in
		 * the Capas legend at once — all three read it out of this one property
		 * through `indexSubcategories()`, so none of them holds a copy that can
		 * disagree. Nothing else is refetched and the Revision cursor is not
		 * advanced, for the reason `rename()` gives.
		 *
		 * @param root0
		 * @param root0.categorySlug
		 * @param root0.glyph
		 */
		async chooseGlyph({ categorySlug, glyph }) {
			await this.writeTree(
				'put',
				categoryUrl(categorySlug),
				{ glyph },
				'No se pudo cambiar el pictograma. Revisa la conexión e inténtalo de nuevo.',
			)
		},

		/**
		 * Add a Category (#45), with the pictogram picked for it (#46).
		 *
		 * The label and the mark go up. The server derives the slug and ASSIGNS the
		 * colour from the vetted spare list (ADR-0017), which is why there is no
		 * colour input here or anywhere else: the constraints — 3:1 against white
		 * and against the dark theme, and separation from every other Category
		 * under three dichromacies — cannot be satisfied by eye, and an input that
		 * accepts a failing value is worse than no input. The pictogram is the
		 * opposite half of that same ADR: no software guesses which mark means
		 * «comité de vivienda», so it is the one thing a person answers. Empty
		 * when nothing was picked, and then the Category draws the neutral.
		 *
		 * The answer is the whole tree, swapped in exactly as a rename's is, which
		 * is what puts the new Category in the Capas panel, in the Subcategoría
		 * picker and in Análisis at once. The same ponytail ceiling
		 * `addSubcategory()` names applies unchanged — a colleague's open browser
		 * learns about it on their next load.
		 *
		 * When no spare is left the server hands back the neutral, and that is the
		 * whole of the signal: `DEFAULT_SECTOR_COLOUR` on a Category means the app
		 * had no distinguishable colour to give. Nothing extra travels on the
		 * response to say so, because a flag would be a second description of the
		 * same fact that could disagree with the colour it describes.
		 *
		 * It is a notice and not an error. ADR-0013 holds that hue only groups
		 * Categories into families and the pictogram is what identifies them, so a
		 * Category without a distinct hue is doing what that ADR says every
		 * Category does anyway — and a refusal-coloured note card over a Category
		 * that was created correctly would send somebody looking for the failure.
		 *
		 * @param root0
		 * @param root0.label
		 * @param root0.glyph
		 */
		async addCategory({ label, glyph }) {
			const before = this.taxonomy
			const data = await this.writeTree(
				'post',
				'/apps/territorio/categories',
				{ label, glyph },
				'No se pudo agregar la categoría. Revisa la conexión e inténtalo de nuevo.',
			)
			if (data === null) {
				return
			}

			const added = data.find((category) => !before
				.some((existing) => existing.id === category.id))
			if (added?.color === DEFAULT_SECTOR_COLOUR) {
				this.taxonomyNotice = `Se agregó «${added.label}», pero ya no quedan colores `
					+ 'que se distingan entre sí: se muestra en gris y se reconoce por su '
					+ 'pictograma, como todas las categorías.'
			}
		},

		/**
		 * Remove a Category, or a Subcategory of one (#47).
		 *
		 * Addressed by slug like every other write on this panel, and with no
		 * body: ADR-0016 refuses a Category that still holds records rather than
		 * emptying or retiring them, so there is nothing for the browser to
		 * choose and no `?force` to send.
		 *
		 * The answer is the whole tree, swapped in exactly as a rename's is —
		 * which is what takes the removed row out of the Capas panel, the
		 * Subcategoría picker and Análisis at once with no reload.
		 *
		 * `forgetRemoved()` is the part a swap alone does not do. The filter is
		 * this browser's own and records what is HIDDEN, so a Subcategory that
		 * was ticked off and then removed leaves an id naming nothing: the
		 * filter still counts as narrowing with nothing hidden.
		 *
		 * The records are not refetched, and they do not need to be: a removal
		 * only gets this far when nothing is filed under the row, so no Feature
		 * in `features` can be pointing at it. The refusal is what guarantees
		 * that — which is the same reason nothing here has to worry about
		 * FeatureList drawing «Clasificación desconocida».
		 *
		 * The same ponytail ceiling `addSubcategory()` names applies unchanged: a
		 * removal does not advance the Revision cursor (ADR-0002's counter hangs
		 * on a Feature id and a Category is not a Feature), so a colleague's open
		 * browser still lists the removed row until it reloads. Nothing can be
		 * filed under it there either — the server refuses a Feature carrying a
		 * Subcategory id that is gone — so what they see is a stale panel, not a
		 * record going astray.
		 *
		 * @param root0
		 * @param root0.categorySlug
		 * @param root0.subcategorySlug
		 */
		async removeFromTaxonomy({ categorySlug, subcategorySlug }) {
			const data = await this.writeTree(
				'delete',
				categoryUrl(categorySlug, subcategorySlug),
				undefined,
				'No se pudo quitar. Revisa la conexión e inténtalo de nuevo.',
			)
			if (data !== null) {
				this.filter = forgetRemoved(this.filter, data)
			}
		},

		/** One message at a time, and never one left over from something else. */
		clearTaxonomyMessage() {
			this.taxonomyError = ''
			this.taxonomyNotice = ''
		},

		/**
		 * Add a Subcategory under a Category (#44).
		 *
		 * Only a label goes up: the slug is derived by the server, because it is
		 * the identifier every record is filed under and nobody should be able to
		 * type one that collides or reads as something else (#40).
		 *
		 * The answer is the whole tree, swapped in here exactly as a rename's is
		 * — which is what puts the new Subcategory in the Capas panel and in the
		 * Subcategoría picker at once, with no reload and no second copy that can
		 * disagree.
		 *
		 * ponytail: nothing tells the browsers that are already open. Adding does
		 * not advance the Revision cursor, for the same reason a rename does not
		 * (ADR-0002's Consequences: the counter hangs on a Feature id and
		 * a Subcategory is not a Feature) — but a rename only leaves a colleague
		 * reading a stale label, and this leaves them with no entry for the new id
		 * at all. `poll()` delivers the first record filed under it within seconds,
		 * `indexSubcategories()` has no key for it, and FeatureList then draws it
		 * as «Clasificación desconocida» in UNKNOWN_COLOUR — the pair this repo
		 * chose to mean a broken reference — until that browser reloads.
		 * The ceiling is accepted for the thin create path; the upgrade is a GET on
		 * the taxonomy and a refetch from `poll()` when an incoming Feature carries
		 * a subcategoryId `subcategories` does not hold. That is a route, a
		 * controller and their tests — a slice of its own, not a few lines here:
		 * the taxonomy has no GET today, it is only ever served in initial state.
		 *
		 * Nothing here can name `division_territorial`: the «+» is only drawn for
		 * the Categories the `treeOf` filter in taxonomy.js keeps, and that one is
		 * not among them (a territorial division is drawn on the map, not typed —
		 * CONTEXT.md). The route itself still accepts it, deliberately: refusing it
		 * server-side would contradict #44's own criterion («under any Category»)
		 * on the say-so of a lander rather than a decision, and the damage a
		 * hand-posted row does is bounded and visible — the `divisionsOf` filter
		 * would draw one more toggle beside the tree, filtering a division nothing
		 * is filed under. Worth an issue, not a silent narrowing of the API.
		 *
		 * @param root0
		 * @param root0.categorySlug
		 * @param root0.label
		 */
		async addSubcategory({ categorySlug, label }) {
			await this.writeTree(
				'post',
				`${categoryUrl(categorySlug)}/subcategories`,
				{ label },
				'No se pudo agregar la subcategoría. Revisa la conexión e inténtalo de nuevo.',
			)
		},

		/**
		 * Bring a Retired record back to the live set: «Deshacer» after «Retirar» (#316).
		 *
		 * @param {number} id the record's id
		 */
		async restore(id) {
			try {
				const { data } = await axios.post(generateUrl(`/apps/territorio/features/${id}/restore`))
				this.mergeFeature(data)
				this.searchPlaces()
			} catch (exception) {
				showError(await messageFrom(exception, 'No se pudo restaurar el registro.'))
			}
		},

		/**
		 * The card's «Mover» (#317): that Place's pin alone drags, until a drop, Esc or
		 * the card's close. On a phone the card covers half the map: it closes first (#470).
		 */
		async startMoving() {
			const id = this.selectedId
			if (this.phone) {
				this.closeDraft()
			}
			if (this.pane !== 'mapa') {
				this.pane = 'mapa'
				await this.$nextTick()
			}
			this.movingId = id
			this.setMapMode('moving')
		},

		/**
		 * A dropped pin (#317): saved at once, and «Deshacer» writes the earlier coordinate back.
		 *
		 * @param {{id: number, lat: number, lon: number}} drop the Place and where its pin landed
		 */
		async dropPlace({ id, lat, lon }) {
			this.setMapMode(null)
			const before = featureById(this.features, this.retiredFeatures, id).geometry.coordinates
			if (await this.moveTo(id, [lon, lat])) {
				showUndo('Movido', () => this.moveTo(id, before))
			}
		},

		/**
		 * Write a Place at `coordinates`, a Revision (#317). Its pin is drawn there at once and
		 * goes back if the server refuses; an open record takes the coordinate and its Historial.
		 * An answer that lands after a newer move of the same Place has started changes nothing.
		 *
		 * @param {number} id the Place's id
		 * @param {number[]} coordinates [longitude, latitude], as GeoJSON orders them
		 * @return {Promise<boolean>} whether the server stored it and no newer move started meanwhile
		 */
		async moveTo(id, coordinates) {
			const move = (this.moves[id] ?? 0) + 1
			this.moves[id] = move
			const place = featureById(this.features, this.retiredFeatures, id)
			const moved = { ...place, geometry: { type: 'Point', coordinates } }
			try {
				// Inside the try, before the optimistic merge: anything after this that
				// throws still reaches the finally and unmarks, so the feed is never
				// left muted for this Place.
				this.movesInFlight.add(id)
				this.mergeFeature(moved)
				const { data } = await axios.put(
					generateUrl(`/apps/territorio/features/${id}`),
					payload(draftFrom(moved), this.taxonomy),
				)
				if (this.moves[id] !== move) {
					return false
				}
				this.mergeFeature(data)
				if (this.draft?.id === id) {
					// The Sector and the Unidad Vecinal follow the coordinate (ADR-0008).
					const { lat, lon, sectorId, unidadVecinalId } = draftFrom(data)
					Object.assign(this.draft, { lat, lon, sectorId, unidadVecinalId })
					this.loadHistory(id)
				}
				return true
			} catch (exception) {
				if (this.moves[id] !== move) {
					return false
				}
				this.mergeFeature(place)
				showError(await messageFrom(exception, 'No se pudo mover el registro.'))
				return false
			} finally {
				// Unmark only while this move is still the newest: a move that overtook
				// this one has marked the Place again and owns the unmark.
				if (this.moves[id] === move) {
					this.movesInFlight.delete(id)
				}
			}
		},

		/**
		 * A Unidad Vecinal is read from the cadastre: no «Editar», «Mover» or «Retirar» on its card (#303).
		 *
		 * @param {object} feature a Feature, or the draft of one
		 * @return {boolean}
		 */
		isUnidadVecinal(feature) {
			return isUnidadVecinalSubcategory(this.taxonomy, feature.subcategoryId)
		},

		startNew() {
			this.selectedId = null
			this.error = ''
			this.gpsNote = ''
			this.openDraft({ ...blankDraft(), subcategoryId: defaultSubcategoryId(this.taxonomy) })
		},

		/**
		 * «Lugar aquí» (#325): a phone drops the new Place at the device's own position,
		 * with the Exactitud the accuracy earns — exacta at 30 m or better — and one line
		 * in the form saying both. A location the browser will not give says one line
		 * and creates nothing.
		 */
		placeHere() {
			// A cold fix takes seconds while the app stays interactive: only the
			// newest press, landing on the draft it left, opens the form — the same
			// guard moveTo's counter gives an answer that arrives late.
			const press = (this.placePresses ?? 0) + 1
			this.placePresses = press
			const draftAtPress = this.draft
			navigator.geolocation.getCurrentPosition(
				(fix) => {
					if (press !== this.placePresses || this.draft !== draftAtPress) {
						return
					}
					const accuracy = fix.coords.accuracy
					const quality = accuracy !== null && accuracy !== undefined && accuracy <= 30
						? 'exacta'
						: 'aproximada'
					this.selectedId = null
					this.error = ''
					this.gpsNote = `Ubicación por GPS (±${Math.round(accuracy ?? 0)} m): ${quality}.`
					this.openDraft({
						...blankDraft(),
						subcategoryId: defaultSubcategoryId(this.taxonomy),
						lat: fix.coords.latitude.toFixed(7),
						lon: fix.coords.longitude.toFixed(7),
						locationQuality: quality,
					})
				},
				() => showError('No se pudo obtener tu ubicación.'),
			)
		},

		/**
		 * A dragged vertex, straight from the map.
		 *
		 * @param geometry
		 */
		reshapeDraft(geometry) {
			if (this.draft !== null) {
				this.draft.geometry = geometry
			}
		},

		/**
		 * Clicking the map fills in the open draft's coordinates only in placing,
		 * the map mode the map's click guards read: a saved Place
		 * in the read-only card is not waiting for one (#194), and a drawn shape has
		 * no single coordinate — it is edited by dragging its vertices instead.
		 *
		 * @param root0
		 * @param root0.lat
		 * @param root0.lon
		 */
		placeDraft({ lat, lon }) {
			if (this.mapMode !== 'placing') {
				return
			}

			this.draft.lat = lat.toFixed(7)
			this.draft.lon = lon.toFixed(7)
		},

		/**
		 * The form's «Imprimir»: fit the map to the sheet, then ask the browser to print.
		 * The sheet's layout is this component's (`territorio-app--sheet`).
		 */
		async printSheet() {
			await this.$refs.mapComponent.fitSheet((on) => this.$el.classList.toggle('territorio-app--sheet', on))
			window.print()
		},

		/** The date «Imprimir» prints. */
		printDate() {
			return new Date().toLocaleDateString('es-CL')
		},

		closeDraft() {
			if (this.mapMode === 'moving') {
				this.setMapMode(null)
			}
			this.draft = null
			this.selectedId = null
			this.history = []
		},

		async save() {
			this.saving = true
			this.error = ''
			// loadHistory()'s capture-then-compare, by identity: a new record has no id until the response (#198).
			const sent = this.draft

			try {
				const isNew = sent.id === null
				const { data } = isNew
					? await axios.post(generateUrl('/apps/territorio/features'), payload(sent, this.taxonomy))
					: await axios.put(
							generateUrl(`/apps/territorio/features/${sent.id}`),
							payload(sent, this.taxonomy),
						)

				this.mergeFeature(data)
				if (isNew) {
					// The answers may still offer the place just recorded: the next search leaves it out.
					this.searchPlaces()
					showUndo('Guardado', () => this.retire(data.id))
				}
				// The cursor is deliberately NOT advanced here. Jumping it to our
				// own Revision skips every change that landed between our last poll
				// and this save — a colleague's edit at Revision 11 is lost for good
				// once our save banks 12. Letting the next poll re-deliver our own
				// record costs one merge, and mergeFeature is idempotent.
				// Closed or replaced meanwhile: the open draft is left alone, as poll() leaves it.
				if (this.draft !== sent) {
					return
				}
				this.selectedId = data.id
				this.draft = draftFrom(data)
				this.editing = false
				// The save ends the form the GPS line named the origin of; the
				// record's later edits are its own (#325).
				this.gpsNote = ''
				// This save wrote a Revision, and the sidebar is still showing the
				// ones from before it.
				this.loadHistory(data.id)
			} catch (exception) {
				// 422 carries a message naming what to fix; anything else does not.
				this.error = await messageFrom(exception, 'No se pudo guardar. Revisa la conexión e inténtalo de nuevo.')
				safeError('could not save the feature', exception)
			} finally {
				this.saving = false
			}
		},
	},
}
</script>

<style scoped lang="scss">
.territorio-card__mark {
	align-self: center;
}

.territorio-card__actions {
	display: flex;
	flex-wrap: wrap;
	gap: 8px;
	padding-block-end: 8px;
}

// A long name or Subcategory wraps instead of being cut off. NcAppSidebar's own rule is as
// specific as its five classes, so this one names them too.
.territorio-light-theme :deep(.app-sidebar .app-sidebar-header__desc .app-sidebar-header__name-container :is(.app-sidebar-header__mainname, .app-sidebar-header__subname)) {
	white-space: normal;
}

// Destructive, and not the primary action: an outline in the error colour beside
// the filled Editar. `tertiary` is transparent with a transparent border, so
// colouring the border is what draws the outline.
//
// `--color-error-text` (#8A0000), NOT `--color-error`. In this Nextcloud
// `--color-error` is #FFE7E7 — the pale tint an error BANNER is filled with, a
// background colour — so the button came out at 1.18:1 against the bar, which is
// near-white text on white: measured in the browser, not read off a stylesheet.
// `--color-error-text` is the theme's readable foreground red and flips with the
// theme the same way. The browser gate asserts the contrast now.
//
// Selected through the group rather than on its own: NcButton's own
// `.button-vue--tertiary[data-v-…]` has the same specificity as a bare scoped
// class, so which one won would come down to the order style-loader happened to
// inject them in — an outline that is there or not there depending on the build.
.territorio-card__actions .territorio-card__retire {
	border-color: var(--color-error-text);
	color: var(--color-error-text);
}

.territorio-app-viewport {
	position: relative;
	width: 100%;
	height: 100%;
	min-height: 0;
	overflow: hidden;
}

.territorio-map-container {
	position: absolute;
	top: 0;
	left: 0;
	width: 100%;
	height: 100%;
	z-index: 1;
}

.territorio-topbar {
	position: absolute;
	top: 12px;
	// Clear of the navigation's toggle, which sits in the map's top-left corner.
	left: calc(var(--default-clickable-area) + 2 * var(--app-navigation-padding));
	right: 12px;
	z-index: 1200;
	display: flex;
	flex-wrap: wrap;
	align-items: flex-start;
	gap: 12px;
	// The strip itself lets clicks through to the map between its controls; the
	// controls take them back. Without this the search box inherited
	// `none` and a click on them landed on the map underneath.
	pointer-events: none;

	> * {
		pointer-events: auto;
	}
}

.territorio-topbar__actions {
	display: flex;
	flex-wrap: wrap;
	align-items: center;
	gap: 8px;
	// Wrapped on a narrow map, the strip spans the map's width: like the topbar, it
	// lets clicks through to what is under its gaps («Capas») and its controls take them.
	pointer-events: none;

	> * {
		pointer-events: auto;
	}
}

// On the map's own surface, so the measured line and the placing hint read over any tile.
.territorio-measure,
.territorio-placing,
.territorio-drawing {
	display: flex;
	flex-wrap: wrap;
	align-items: center;
	gap: 8px;
	background: var(--color-main-background);
	border-radius: var(--border-radius-large);
	box-shadow: 0 2px 6px var(--color-box-shadow);

	// The line wraps before a button does: a squeezed NcButton cuts its label off (#425).
	&__line {
		flex: 1 1 10em;
		padding-inline-start: 12px;
	}
}

// Below the three views the record or the list scrolls on its own, as one column.
.territorio-navigation :deep(.app-navigation__body) {
	display: flex;
	flex-direction: column;
	overflow: hidden;
}

.territorio-navigation__panes {
	flex: 0 0 auto;
}

// The OpenStreetMap credit's strip at the map's foot. The Tile Usage Policy asks that the
// credit never sit under other UI.
$credit-strip: 28px;

// Below 1024px the navigation lies over the map and would meet the credit Leaflet draws
// at its bottom-right, so the navigation stops short of its strip.
@media only screen and (width < 1024px) {
	.territorio-navigation.app-navigation {
		height: calc(100% - $credit-strip);
	}
}

// A phone (#324): every button at least 44 px, the map's corner controls at its bottom
// right above the credit, and a record or a form as a bottom sheet over the map.
.territorio-phone {
	--default-clickable-area: 44px;

	// Closed, the navigation opens from ☰ (MenuButton) instead of its own toggle.
	.territorio-navigation.app-navigation--closed :deep(.app-navigation-toggle-wrapper) {
		display: none;
	}

	.territorio-topbar {
		left: 12px;
	}

	.territorio-content .territorio-main__error {
		margin-left: 12px;
	}

	.territorio-fullscreen-view {
		left: 0;
	}

	// The strip's controls wrap beside «Más ⋯» instead of below it: the row this saves
	// keeps the drawing bar clear of the zoom at 320x568 (#427).
	.territorio-topbar__actions {
		display: contents;
	}

	:deep(.leaflet-top.leaflet-right) {
		top: auto;
		bottom: $credit-strip;
	}

	// A sheet open rises over the map's foot, where OpenStreetMap's credit lives:
	// the credit lifts clear of it — nothing hides the credit (ADR-0021), not even
	// a sheet — and settles back at the foot when the sheet closes.
	:deep(.territorio-map--sheet .leaflet-bottom.leaflet-right) {
		bottom: 50%;
	}

	:deep(.leaflet-bar a) {
		width: var(--default-clickable-area);
		height: var(--default-clickable-area);
		line-height: var(--default-clickable-area);
	}

	// As wide as the content, which Nextcloud makes narrower than its own 100vw.
	:deep(.app-sidebar) {
		top: auto;
		bottom: 0;
		width: 100%;
		// Half the screen, the rest of it for the map a person is working on.
		height: 50%;
		border-radius: var(--border-radius-large) var(--border-radius-large) 0 0;
		box-shadow: 0 -2px 6px var(--color-box-shadow);
	}
}

.territorio-navigation__list {
	display: flex;
	flex-direction: column;
	flex: 1 1 auto;
	min-height: 0;
	overflow-y: auto;
}

// FeatureList's root carries Nextcloud's own `.app-content-list`, which the core
// stylesheet pins to 300px: the navigation's padding leaves it less.
.territorio-navigation__list :deep(.app-content-list) {
	width: 100%;
	max-width: none;
	flex: 1 1 auto;
	border-inline-end: none;
}

// The refusal takes its own height above whichever view shows.
.territorio-content {
	display: flex;
	flex-direction: column;

	.territorio-main__error {
		// Clear of the navigation's toggle, as the topbar is.
		margin: 12px 12px 12px calc(var(--default-clickable-area) + 2 * var(--app-navigation-padding));
		flex: 0 0 auto;
	}
}

.territorio-analysis-selection {
	display: flex;
	align-items: center;
	justify-content: space-between;
	gap: 8px;
	padding: 8px 12px;
	border-bottom: 1px solid var(--color-border);
	font-size: var(--font-size-small);
}

.territorio-fullscreen-view {
	position: absolute;
	// Clear of the navigation's toggle, as the topbar is.
	inset: 0 0 0 calc(var(--default-clickable-area) + 2 * var(--app-navigation-padding));
	z-index: 1100;
	background: var(--color-main-background, #ffffff);
	overflow-y: auto;
}

// «Imprimir» (#323): its header, north arrow and footer are for paper only.
.territorio-print {
	display: none;
}

// The sheet: on paper, and on screen while the map measures it (#323).
@mixin territorio-sheet {
	// The map pane alone, as one sheet: the header above the map, the footer below it.
	// The box is the sheet's own size, pinned by the vars, not inset 0: the base
	// viewport's height leaves room for the topbar, and a print emulation mixes that
	// rule into the sheet layout — the map would be fitted to a box paper never
	// shows, and the view's centre would sit off the sheet's centre.
	.territorio-app-viewport {
		position: fixed;
		top: 0;
		left: 0;
		width: var(--territorio-sheet-width);
		height: var(--territorio-sheet-height);
		z-index: 10000;
		display: flex;
		flex-direction: column;
		background: var(--color-main-background);
	}

	.territorio-topbar {
		display: none;
	}

	.territorio-map-container {
		position: relative;
		flex: 1 1 auto;
		min-height: 0;
		height: auto;
	}

	.territorio-print {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 12px;
		margin: 0;
		padding: 8px 0;
	}

	.territorio-print__title,
	.territorio-print__establishment,
	.territorio-print__date {
		margin: 0;
	}

	// The centre's name, from the variable the suite's top bar shows (gestion-aio's theme);
	// a plain Nextcloud has none and prints its theming name (#424).
	.territorio-print__establishment::before {
		content: var(--aps-establishment, attr(data-theming-name));
	}

	.territorio-print__north {
		position: absolute;
		top: 8px;
		right: 8px;
		z-index: 1000;
		flex-direction: column;
		gap: 0;
		padding: 4px 8px;
		font-weight: bold;
		background: var(--color-main-background);
		border-radius: var(--border-radius);
	}

	.territorio-print__legend {
		display: flex;
		flex-wrap: wrap;
		gap: 4px 12px;
		margin: 0;
		padding: 0;
		list-style: none;

		li {
			display: flex;
			align-items: center;
			gap: 4px;
		}
	}

	// Paper drops backgrounds unless asked to keep them.
	.territorio-print__swatch {
		width: 12px;
		height: 12px;
		border-radius: 50%;
		print-color-adjust: exact;
	}
}

@media print {
	@include territorio-sheet;
}

// «Imprimir» lays the sheet out on screen for as long as the map takes to measure it,
// at the size PrintForm gives the sheet less its margin.
.territorio-app--sheet {
	@include territorio-sheet;
}
</style>

<style lang="scss">
// Leaflet's scale bar is for paper only (#323): TerritorioMap adds it for «Imprimir».
.territorio-map .leaflet-control-scale {
	display: none;
}

@media print {
	// One sheet: the page clips whatever lies below the map pane.
	html,
	body {
		height: 100%;
		overflow: hidden;
	}

	// Nextcloud's header, the navigation, the sidebar and every floating control
	// leave paper; the scale bar and OpenStreetMap's credit (ADR-0021) stay on the map.
	#header,
	.app-navigation,
	.app-sidebar,
	.leaflet-control:not(.leaflet-control-scale, .leaflet-control-attribution) {
		display: none !important;
	}

	// Nextcloud's frame is fixed and offset — #content sits below the header with
	// 50px 8px 8px margins, .app-territorio carries the same — and a print layout
	// lays a fixed descendant at its flow position in that frame, which pushed the
	// sheet (8, 50) into the page: its right and bottom parts past the paper.
	// Flatten the frame, and the sheet's fixed box sits at the page's own origin.
	// Nextcloud's blur on it would clip the sheet to the frame, which has no width here (#447).
	#content,
	.app-territorio {
		backdrop-filter: none !important;
		position: static !important;
		inset: auto;
		margin: 0 !important;
		padding: 0 !important;
	}

	.territorio-map .leaflet-control-scale {
		display: block;
	}
}
</style>
