<template>
	<div class="territorio-map" :style="tileInks">
		<NcNoteCard
			v-if="basemapUnreachable && !basemapNoticeDismissed"
			type="warning"
			class="territorio-map__notice">
			No se pudo cargar el fondo de mapa. El mapa sigue disponible; solo falta
			la imagen de fondo.
			<NcButton variant="tertiary" @click="basemapNoticeDismissed = true">
				Ocultar
			</NcButton>
		</NcNoteCard>

		<NcNoteCard
			v-if="locateNotice"
			:type="locateNoticeType"
			class="territorio-map__notice"
			data-testid="locate-notice">
			{{ locateNotice }}
		</NcNoteCard>

		<div ref="container" class="territorio-map__canvas" data-testid="map-canvas" />

		<!--
			The map's own controls, mounted only once the map handle exists: the
			handle is deliberately non-reactive (created() below), and a child's
			mounted() runs BEFORE this component's own — so `mapReady` gates each
			child until this one has finished building the map it hands over.

			In this order on purpose: Leaflet stacks a corner's controls in the
			order they are added, which puts the parent's slot («Capas») under
			«¿Dónde estoy?».
		-->
		<LocateControl v-if="mapReady" :map="map" @notice="onLocateNotice" />
		<slot v-if="mapReady" :map="map" />

		<!-- The card of the OpenStreetMap place gone to: Leaflet keeps it beside its pin. -->
		<Teleport v-if="found !== null && !found.street" :to="foundCardContent">
			<div class="territorio-found-card__body">
				<strong>{{ found.title }}</strong>
				<!-- Stopped here and below: it closes the card, and Leaflet would take the click for one on the map, which moves the pin. -->
				<NcButton variant="tertiary" aria-label="Cerrar" @click.stop="$emit('closeFound')">
					<template #icon>
						<NcIconSvgWrapper :path="mdiClose" />
					</template>
				</NcButton>
			</div>
			<div>
				{{ found.kind }}<template v-if="found.address">
					· {{ found.address }}
				</template>
			</div>
			<NcButton
				class="territorio-found-card__add"
				variant="primary"
				wide
				@click.stop="$emit('addFound')">
				<template #icon>
					<NcIconSvgWrapper :path="mdiPlus" />
				</template>
				Agregar al mapa
			</NcButton>
		</Teleport>
	</div>
</template>

<script>
import { mdiClose, mdiMapMarker, mdiPlus } from '@mdi/js'
import axios from '@nextcloud/axios'
import { loadState } from '@nextcloud/initial-state'
import { generateUrl } from '@nextcloud/router'
import L from 'leaflet'
import { MarkerClusterGroup } from 'leaflet.markercluster'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import NcNoteCard from '@nextcloud/vue/components/NcNoteCard'
import LocateControl from './LocateControl.vue'
import { makeOperable } from '../a11y.js'
import { safeError } from '../api.js'
import { addBasemap, OSM_ATTRIBUTION } from '../basemap.js'
import { initialView } from '../extent.js'
import { glyphFor } from '../glyphs.js'
import { keepLastExtent, readLastExtent } from '../lastExtent.js'
import { diffLayers, pointSignature, shapeSignature } from '../mapdiff.js'
import { labelOptions, PIN_DOT_SIZE, shapeStyle, showsGroundLabels, TILE_INKS } from '../marks.js'
import { clusterIcon, isApproximate, pinIcon } from '../pins.js'
import {
	boundsOfRecords,
	colourOf,
	indexSubcategories,
	UNKNOWN_COLOUR,
} from '../taxonomy.js'

import 'leaflet/dist/leaflet.css'
import '@geoman-io/leaflet-geoman-free'
import '@geoman-io/leaflet-geoman-free/dist/leaflet-geoman.css'

// «Medir»'s Geoman draw: the Polygon draw under a name of its own, so its events
// are told apart from a Sector's and never become a draft (#322).
const MEASURE = 'Measure'

export default {
	name: 'TerritorioMap',

	components: { LocateControl, NcButton, NcIconSvgWrapper, NcNoteCard },

	props: {
		features: { type: Array, required: true },
		taxonomy: { type: Array, required: true },
		selectedId: { type: Number, default: null },
		// The shape the open draft carries, drawn dashed, its vertices draggable
		// while `draftEditable` says so. Owned by App.vue: this component renders
		// it and reports the user's edits back, so there is one geometry and not two.
		draftGeometry: { type: Object, default: null },
		// Whether those vertices may be dragged: the record is new, or «Editar» was
		// pressed. Owned by App.vue, which alone knows the form's edit state (#195).
		draftEditable: { type: Boolean, default: false },
		// The new Place's geometry while it is placed, drawn as a draggable pin; null for none (#315).
		draftPin: { type: Object, default: null },
		draftColour: { type: String, default: null },
		// What the drafted record is FILED as, so the draft layer draws it the way
		// drawShapes would have. `draftFrom` copies the geometry of any opened
		// shape record onto the draft (App.vue), so this is a Unidad Vecinal
		// whenever one is opened from the list — and a cadastre boundary does not
		// become figure by being looked at (#21). Null for a brand-new drawing,
		// which nothing has filed yet. Taken from the draft rather than looked up
		// in `features`, for the reason `draftColour` is: `features` is the
		// FILTERED set, and a Capas toggle must not change how a shape is drawn.
		draftSubcategoryId: { type: Number, default: null },
		// And what it is CALLED, for the same reason and from the same place. The
		// draft layer replaces the opened record on screen (drawShapes skips it),
		// so without this an open Sector was the one Sector on the map with no
		// permanent label — «a Sector carries a permanent label at its centroid»
		// (#21) being false for precisely the record being worked on.
		draftName: { type: String, default: '' },
		// App's one map mode: 'placing', 'drawing', 'measuring', 'moving' or null. In a
		// mode a click belongs to the map — including on top of a Sector or a Unidad
		// Vecinal, which otherwise swallow the click to open their record.
		mode: { type: String, default: null },
		// The Geoman tool 'drawing' arms: 'Line' draws a Route, 'Polygon' a Zone (#319).
		drawTool: { type: String, default: 'Line' },
		// The Place whose pin drags, for «Mover» (#317); every other pin pans the map.
		movingId: { type: Number, default: null },
		// The OpenStreetMap result gone to, which is not the Registry's: a place under a pin and a card,
		// a street under a mark; null for none.
		found: { type: Object, default: null },
	},

	emits: ['mapClick', 'select', 'draw', 'reshape', 'measure', 'extent', 'move', 'closeFound', 'addFound'],

	setup() {
		return { mdiClose, mdiPlus }
	},

	data() {
		return {
			// Bound on the root, so the labels and pins inside the map read them (marks.js).
			tileInks: TILE_INKS,
			// The Comuna this install serves and its extent (ADR-0021), for the opening view.
			comuna: loadState('territorio', 'comuna'),
			// The basemap's latest reachability verdict, announced by basemap.js.
			// Only «no tile has ever loaded» is a verdict, a mid-session blip is
			// retryTile's business and not the banner's. The map, the pins and
			// everything drawn on top keep working whichever way it points.
			basemapUnreachable: false,
			// Whether the person has already read the basemap warning and sent
			// it away. The verdict itself stays in `basemapUnreachable` — the
			// map keeps working either way, and a banner that outlives its
			// reading crowds the canvas for the rest of the session.
			basemapNoticeDismissed: false,
			// The reshape we last told the parent about, cleared as soon as it comes
			// back: redrawing on our own edit would tear the layer out from under the
			// hand still dragging its vertex.
			//
			// ponytail: compares the serialised geometry, which is exact here because
			// both sides are the same numbers from the same layer. It is only ever
			// allowed to skip ONE redraw — holding it would silence a later, real
			// change that happens to look identical, which is precisely what
			// reopening a saved Sector produces.
			reported: '',

			// The locate control's notices, kept here because this template is
			// the only place they are drawn; the control itself (and its
			// `locating` flag) lives in LocateControl.vue and emits them.
			locateNotice: '',
			locateNoticeType: 'warning',
			// Flipped at the END of mounted(), once `map` exists: gates
			// <LocateControl v-if="mapReady"> — see the template.
			mapReady: false,
			// Whether «Medir»'s ring is closed, which ends Geoman's listening while the mode stays.
			ringClosed: false,
		}
	},

	computed: {
		/** Shared with the list, so a marker can never disagree with its legend. */
		subcategories() {
			return indexSubcategories(this.taxonomy)
		},

		/** The Geoman tool armed by the 'drawing' mode, or null outside it. */
		drawing() {
			return this.mode === 'drawing' ? this.drawTool : null
		},

		/** Whether a click on a cluster or a pin is a point for Geoman: while drawing, or measuring an open ring (#319, #386, #387). */
		takesPoints() {
			return this.drawing !== null || (this.mode === 'measuring' && !this.ringClosed)
		},

		/** The drafted record's Subcategory slug; null for a new drawing. */
		draftSlug() {
			return this.subcategories.get(this.draftSubcategoryId)?.slug ?? null
		},

		/** Only Features with a geometry can be drawn; the rest are Datos-only. */
		mappable() {
			return this.features.filter((feature) => feature.geometry !== null)
		},

		/** A single location gets a pin… */
		points() {
			return this.mappable.filter((feature) => feature.geometry.type === 'Point')
		},

		/** …and anything with an extent — a Sector, a route — is drawn as itself. */
		shapes() {
			return this.mappable.filter((feature) => feature.geometry.type !== 'Point')
		},
	},

	watch: {
		// The tool to draw with while 'drawing', else null. While drawing, the Boundary features in
		// view show as snap targets.
		drawing(now, before) {
			if (before !== null) {
				this.map.pm.Draw[before].disable()
			}
			if (now !== null) {
				this.armDraw()
				this.drawBoundaryFeatures()
			} else {
				this.removeBoundaryFeatures()
			}
		},

		takesPoints(takesPoints) {
			this.markers.options.zoomToBoundsOnClick = !takesPoints
			this.markers.options.spiderfyOnMaxZoom = !takesPoints
			this.map.doubleClickZoom[takesPoints ? 'disable' : 'enable']()
		},

		// Measuring arms the MEASURE draw; leaving it takes its drawing off the map.
		// Placing wears leaflet.css's crosshair, over every Feature too (#315).
		mode(now, before) {
			this.map.getContainer().classList.toggle('leaflet-crosshair', now === 'placing')
			if (before === 'measuring') {
				this.map.pm.Draw[MEASURE].disable()
				this.measuredLayer?.remove()
				this.measuredLayer = null
				this.ringClosed = false
			}
			if (now === 'measuring') {
				this.$emit('measure', null)
				// Each vertex lands where the click is, not on one snapped 20 px away.
				this.map.pm.enableDraw(MEASURE, { snappable: false })
			}
		},

		// Not deep, for the reason `boundaries()` below gives: `mappable` filters a
		// prop that is itself a filter, so both hand back a new array on every
		// recompute and a shallow watcher already sees every change. `mergeFeature`
		// replaces records wholesale and nothing in src/ edits one in place, so the
		// deep traverse only walked every position of every polygon — on every poll
		// merge, every Capas toggle, and every keystroke in the search box.
		mappable() {
			this.drawMarkers()
			this.drawShapes()
		},

		selectedId() {
			this.drawMarkers()
			this.drawShapes()
		},

		// «Mover» (#317): the pin it names drags, and the one before stops. That one may sit in a
		// cluster bubble, off the map with no `dragging`: Leaflet's onAdd reads options.draggable.
		movingId(now, before) {
			const previous = this.pointLayers.get(before)?.layer
			if (previous) {
				previous.options.draggable = false
				previous.dragging?.disable()
			}
			const layer = this.pointLayers.get(now)?.layer
			if (layer) {
				layer.options.draggable = true
				layer.dragging?.enable()
				// Its card may be open with the pin panned away or in a cluster bubble: bring it back.
				this.markers.zoomToShowLayer(layer)
			}
		},

		draftGeometry(geometry) {
			// Our own reshape, coming back around; skipped once and then forgotten.
			// Everything else — a draft opened, closed, or reopened later — is a real
			// change, including one that stringifies to exactly the same thing.
			if (JSON.stringify(geometry) === this.reported) {
				this.reported = ''
				return
			}
			this.drawDraft()
			this.drawShapes()
		},

		// Redrawn, never `pm.disable()` on the live layer: disable() fires
		// pm:update after a drag and would report the cancelled shape onto the
		// rebuilt draft (see drawDraft's unbind-first note).
		draftEditable() {
			this.drawDraft()
		},

		draftPin() {
			this.drawDraftPin()
		},

		found() {
			this.drawFound()
		},

		// The new Place's pin wears the Subcategoría picked after the click.
		draftSubcategoryId() {
			this.drawDraftPin()
		},

		draftColour() {
			this.draftLayer?.setStyle(shapeStyle(this.draftSlug, this.draftColour ?? UNKNOWN_COLOUR, true))
		},
	},

	/**
	 * The Leaflet handles, deliberately NOT in data().
	 *
	 * Vue 3 makes everything data() returns deeply reactive, which means every
	 * Leaflet object put there is handed back as a Proxy — and Leaflet's event
	 * bus identifies a listener by its context object. A layer registered raw
	 * and unregistered through a proxy (or the reverse) leaves a handler on the
	 * map pointing at a layer whose `_map` is already null, and the next zoom
	 * calls it: "Cannot read properties of null (reading 'latLngToLayerPoint')".
	 * The map stops drawing from there on.
	 *
	 * That error came back four times under three different guesses at its
	 * cause. This is the cause. Nothing here is ever rendered — the template is
	 * one div — so none of it needed to be reactive in the first place, and an
	 * instance property is both the fix and less work than the proxy was.
	 */
	created() {
		this.map = null
		this.markers = null
		this.outlines = null
		// The drawn layers by record id, beside the signature they were drawn
		// from: what drawMarkers/drawShapes diff against and what they remove
		// through. Non-reactive for the reason every handle here is — a proxied
		// Leaflet layer is the original bug this block exists to prevent.
		this.pointLayers = new Map()
		this.shapeLayers = new Map()
		this.draftLayer = null
		this.draftPinLayer = null
		// The result gone to: its pin and its card, or its mark, and the element the template fills the card through.
		this.foundLayer = null
		this.foundCardContent = document.createElement('div')
		this.measuredLayer = null
		this.boundaryLayer = null
		// Counts the reads of Boundary features, so that a late answer is dropped.
		this.boundaryReads = 0
		this.resizeObserver = null
		this.basemap = null
	},

	mounted() {
		this.map = L.map(this.$refs.container, {
			// Leaflet's default puts the zoom control top-left, under Nextcloud's
			// app navigation toggle on narrow screens.
			zoomControl: false,
			// No animated zoom. This was a guess at the null-map error — the third
			// of three — and it is kept now that created() has the actual cause,
			// because it is still true that layers join and leave these groups
			// from two causes (a five-second poll, a filter change), and an
			// animated zoom is the widest window for a layer swap to land in. A
			// smooth zoom is worth less than the fourth occurrence would cost to find.
			zoomAnimation: false,
		})
		// Leaflet's own titles are English, and they are the only text on the map
		// a screen reader reads out of a control rather than out of a record.
		L.control.zoom({
			position: 'topright',
			zoomInTitle: 'Acercar',
			zoomOutTitle: 'Alejar',
		}).addTo(this.map)
		// «Imprimir»'s scale bar (#323), in metres; App.vue shows it on paper only.
		L.control.scale({ imperial: false }).addTo(this.map)

		// Reopen on this user's last extent (CONTEXT.md "View"). The first time, open
		// where the live records are (initialView, ADR-0021); while their bounds are
		// empty or zero-size (a lone Place), on the Comuna extent, otherwise the middle of
		// the country. Nothing restricts panning afterwards.
		//
		// Set BEFORE a single layer is added, and without animation. A zoom that
		// happens while layers exist runs Leaflet's animation over each of them,
		// and any redraw landing inside that flight leaves it holding a layer whose
		// map is already gone. Moving the view first means there is nothing to
		// animate over. The map is created without a view, so this call is also what
		// gives the layers added below something to join.
		const last = readLastExtent()
		if (last) {
			this.map.setView(last, last.zoom, { animate: false })
		} else {
			const { bounds } = initialView({
				extent: this.comuna.extent,
				recordBounds: boundsOfRecords(this.features),
			})
			this.map.fitBounds(bounds, { padding: [16, 16], animate: false })
		}

		this.basemap = addBasemap(this.map, {
			attribution: OSM_ATTRIBUTION,
			onLoaded: () => { this.basemapUnreachable = false },
			onFailed: () => { this.basemapUnreachable = true },
		})

		// Shapes live in Leaflet's overlayPane and markers in its markerPane, which
		// is what puts a Sector's fill beneath the pins standing on it. Nothing
		// here sets a z-index: the panes already order themselves.
		//
		// The two persistent groups, created and map-added HERE — before the
		// first draw — and kept for the page's life: every later redraw diffs
		// into them instead of swapping in a new one. Map-added first because a
		// layer's element exists only once its group is on the map (`_initPath`
		// runs on add), and drawShapes hands that element to makeOperable the
		// moment it adds a shape.
		this.markers = new MarkerClusterGroup({
			showCoverageOnHover: false,
			animate: false,
			// What a screen reader calls a bubble; the library's own is English.
			clusterLabel: (cluster) => `${cluster.getChildCount()} lugares`,
			// An arrow rather than the method itself: markercluster calls this
			// with the cluster as its only argument and no `this` of ours.
			iconCreateFunction: (cluster) => this.clusterIconFor(cluster),
		})
		this.map.addLayer(this.markers)
		this.markers.on('clusterclick', ({ latlng }) => {
			if (this.takesPoints) {
				this.addPoint(latlng)
			}
		})
		this.outlines = L.featureGroup()
		this.map.addLayer(this.outlines)

		this.setUpDrawing()
		this.drawMarkers()
		this.drawShapes()
		this.drawDraft()

		this.map.on('click', (event) => this.emitMapClick({ lat: event.latlng.lat, lon: event.latlng.lng }))

		this.map.on('zoomend', () => this.updateGroundLabels())
		// Every pan and zoom after the opening is this user's last extent.
		this.map.on('moveend', () => keepLastExtent(this.map))
		this.map.on('moveend', () => this.emitExtent())
		this.map.on('moveend', () => {
			if (this.drawing !== null) {
				this.drawBoundaryFeatures()
			}
		})
		this.emitExtent()
		this.updateGroundLabels()

		// A Leaflet map sized before its container settles renders grey. Nextcloud
		// animates the sidebar and navigation, so observe rather than guess. During a
		// move (a flight while the sidebar slides in) invalidateSize() would fire
		// moveend, and the tiles of every zoom passed would load. There the size is
		// only marked stale: Leaflet 1.9.4's getSize() measures again once
		// `_sizeChanged` is set, so the rest of the flight centres on the new size
		// and the tiles its end asks for are the ones on screen, not the old width's.
		let moving = false
		this.map.on('movestart', () => {
			moving = true
		})
		this.map.on('moveend', () => {
			moving = false
		})
		this.resizeObserver = new ResizeObserver(() => {
			if (moving) {
				this.map._sizeChanged = true
			} else {
				this.map.invalidateSize()
			}
		})
		this.resizeObserver.observe(this.$refs.container)

		// Last, so every handle above exists before the child mounts for it.
		this.mapReady = true
	},

	beforeUnmount() {
		this.resizeObserver?.disconnect()
		// The geolocation watch is stopped in LocateControl's own beforeUnmount
		// — the control that started it owns stopping it.
		this.map?.remove()
	},

	methods: {
		/**
		 * Fit the map to the printed sheet around the view's centre (#323). A browser's
		 * print layout runs no ResizeObserver, so `layOutSheet(true)` lays the sheet out
		 * on screen for the map to measure, and `layOutSheet(false)` undoes it before a
		 * frame shows it. The map keeps the sheet's size until `afterprint`. Resolves once
		 * the sheet's tiles have loaded, for paper to hold them.
		 *
		 * @param {(on: boolean) => void} layOutSheet lays the sheet out on screen with true, undoes it with false
		 */
		async fitSheet(layOutSheet) {
			layOutSheet(true)
			this.map.invalidateSize()
			layOutSheet(false)
			window.addEventListener('afterprint', () => this.map.invalidateSize(), { once: true })
			if (this.basemap.isLoading()) {
				await new Promise((resolve) => this.basemap.once('load', resolve))
			}
		},

		/**
		 * A marker's click never reaches the map, where Geoman listens for the next point.
		 * A double-click is one point: Geoman takes a repeat of the last one as «finish» (#414).
		 *
		 * @param {L.LatLng} latlng where the point goes
		 */
		addPoint(latlng) {
			const { _layer, _hintMarker } = this.map.pm.Draw[this.drawing ?? MEASURE]
			const points = _layer.getLatLngs()
			// Snapped to the shape's first point, a cluster's click would close it (#442). With that
			// point alone there is nothing to close: the click may be a double-click's second.
			if (points.length > 1 && points[0].equals(_hintMarker.getLatLng())) {
				_hintMarker._snapped = false
			}
			// Geoman puts the point where its hint marker snapped, else where the click is.
			const place = _hintMarker._snapped ? _hintMarker.getLatLng() : latlng
			if (!points.at(-1)?.equals(place)) {
				this.map.fire('click', { latlng })
			}
		},

		/**
		 * The only place `map-click` is emitted: by a map click, by a pin click in a map mode,
		 * and by the new Place's pin where it is dropped.
		 *
		 * @param {{lat: number, lon: number}} coordinate where the click lands
		 */
		emitMapClick({ lat, lon }) {
			// While drawing, the click is Geoman's vertex, not a coordinate or a seed (its listener runs after the map's).
			if (this.mode === 'drawing') {
				return
			}

			this.$emit('mapClick', { lat, lon })
		},

		/**
		 * The registries' signature half, as diffLayers wants it: the rows hold
		 * the live layer beside the signature it was drawn from, and the diff
		 * sees only the strings.
		 *
		 * @param registry
		 */
		signaturesOf(registry) {
			return new Map([...registry].map(([id, row]) => [id, row.signature]))
		},

		/**
		 * Draw the markers by diff: a record whose drawn inputs are unchanged
		 * keeps its marker, and only added, changed and removed records touch
		 * the cluster group.
		 *
		 * The whole-group swap this replaced was a workaround from when reactive
		 * Leaflet handles could leave a listener pointing at a layer whose map
		 * was already gone — see created() for the history. The handles are
		 * non-reactive by construction now, so removing from the group the map
		 * is still using is safe, and the five-second poll stops rebuilding
		 * hundreds of identical markers on every delivery.
		 */
		drawMarkers() {
			if (this.map === null) {
				return
			}

			const next = this.points.map((feature) => ({
				id: feature.id,
				signature: pointSignature(feature, this),
				feature,
			}))
			const { added, changed, removed } = diffLayers(this.signaturesOf(this.pointLayers), next)

			// Changed is remove-then-add, never an in-place setIcon: the
			// `territorio` payload on marker.options is every cluster bubble's only
			// view of its records (clusterIconFor below), and rebuilding the marker
			// keeps that payload single-sourced — one builder, one shape of marker,
			// whether the record is new or merely different.
			const dropped = [...removed, ...changed.map(({ id }) => id)]
			if (dropped.length > 0) {
				this.markers.removeLayers(dropped.map((id) => this.pointLayers.get(id).layer))
				dropped.forEach((id) => this.pointLayers.delete(id))
			}

			const fresh = [...added, ...changed].map(({ id, signature, feature }) => {
				const [lon, lat] = feature.geometry.coordinates
				// snapIgnore keeps the pins out of geoman's snap list. A Sector's
				// limit runs along boundaries — a street, a river, another Sector —
				// never through the middle of a school, and without this a vertex
				// dropped near one jumps onto it.
				//
				// `territorio` rides along because a cluster is handed its markers
				// and never their Features: `getAllChildMarkers()` returns
				// `L.Marker`s, so what the bubble has to say about the records
				// under it has to be on the marker by the time it is clustered.
				const marker = L.marker([lat, lon], {
					icon: this.iconFor(feature),
					snapIgnore: true,
					territorio: {
						colour: colourOf(feature, this.subcategories),
						approximate: isApproximate(feature),
					},
				}).on('click', () => {
					// A Marker does not bubble its click, so it takes the map's path itself (#196), at the
					// stored coordinate: in a spiderfied cluster the event's latlng is the spider leg.
					if (this.takesPoints) {
						// Geoman keeps a snapped hint marker's place over the click's: no public option unsnaps it.
						// Even «Medir» snaps, to its ring's first point (#414).
						this.map.pm.Draw[this.drawing ?? MEASURE]._hintMarker._snapped = false
						this.addPoint(L.latLng(lat, lon))
						return
					}
					if (this.mode !== null) {
						this.emitMapClick({ lat, lon })
						return
					}
					this.$emit('select', feature.id)
				}).on('keydown', ({ originalEvent }) => {
					// Leaflet makes a pin focusable but answers no key with a click.
					if (originalEvent.key === 'Enter' && this.mode === null) {
						this.$emit('select', feature.id)
					}
				}).on('dragend', (event) => {
					// Only a pin «Mover» lets drag is ever dropped (#317).
					const dropped = event.target.getLatLng()
					this.$emit('move', { id: feature.id, lat: dropped.lat, lon: dropped.lng })
				})

				return [id, { layer: marker, signature }]
			})
			if (fresh.length > 0) {
				// addLayers, the bulk door: the first draw is one call and a poll
				// that adds three records does not re-cluster per marker.
				this.markers.addLayers(fresh.map(([, row]) => row.layer))
				fresh.forEach(([id, row]) => this.pointLayers.set(id, row))
			}
		},

		/**
		 * The Sectores and other Zones, drawn by diff like the markers.
		 *
		 * The one being edited is never in the diff's next set — excluded below —
		 * so opening a draft on a drawn shape takes the map's copy down as a
		 * removal and closing the draft brings it back as an add. The draft
		 * layer is already showing that shape, and drawing both would leave the
		 * user dragging the vertices of one polygon while looking at another
		 * sitting exactly on top of it.
		 */
		drawShapes() {
			if (this.map === null) {
				return
			}

			const next = this.shapes
				.filter((feature) => this.draftGeometry === null || feature.id !== this.selectedId)
				.map((feature) => ({
					id: feature.id,
					signature: shapeSignature(feature, this),
					feature,
				}))
			const { added, changed, removed } = diffLayers(this.signaturesOf(this.shapeLayers), next)

			const dropped = [...removed, ...changed.map(({ id }) => id)]
			if (dropped.length > 0) {
				dropped.forEach((id) => {
					this.outlines.removeLayer(this.shapeLayers.get(id).layer)
					this.shapeLayers.delete(id)
				})
			}

			[...added, ...changed].forEach(({ id, signature, feature }) => {
				// What a record IS decides how it is drawn: a Unidad Vecinal is read
				// from the cadastre and never drawn by the clinic, so it is ground
				// (#21). The Subcategory slug is the stable identifier — ids differ per
				// install — and the index already carries it.
				const slug = this.subcategories.get(feature.subcategoryId)?.slug ?? null
				const layer = L.GeoJSON.geometryToLayer(feature.geometry)
				layer.setStyle(shapeStyle(
					slug,
					colourOf(feature, this.subcategories),
					feature.id === this.selectedId,
				))
				// A node, not a string. Leaflet's DivOverlay assigns string content with
				// innerHTML, so a stored name was parsed as markup — and while CSP stops
				// script and every exfiltration channel here, nothing covers navigation
				// (issue #62). A text node cannot be parsed at all.
				//
				// A division's label is permanent and at its centroid, which is what
				// identifies a Sector now that its colour is only a wash: Leaflet 1.9
				// falls through to a real area-weighted centroid for `direction:
				// 'center'`, so this costs no plugin and no geometry of our own.
				layer.bindTooltip(document.createTextNode(feature.name), labelOptions(slug))
				// One function for both ways in. A keydown that opened the record
				// itself would go round the map-mode guard below, which is exactly
				// the guard that keeps a click belonging to the map while the map is
				// in a mode (placing or drawing) — and with it whatever draft is open.
				const select = (event) => {
					// While the map is in a mode (placing or drawing), the click belongs
					// to the map: let it through untouched. Once a comuna's Unidades
					// Vecinales are imported they tile the whole view, so swallowing
					// the click here would make it impossible to place a record by
					// clicking — and worse, it would select a cadastre boundary and
					// hand the next save to that instead.
					// While drawing, the click is Geoman's too: it becomes a snapped vertex.
					if (this.mode !== null) {
						return
					}

					// Otherwise a path click reaches the map too, and the map click is
					// "put the open draft here" — so opening a Sector would also move
					// whatever record was open.
					L.DomEvent.stopPropagation(event)
					this.$emit('select', feature.id)
				}

				layer.on('click', select)
				this.outlines.addLayer(layer)
				this.shapeLayers.set(id, { layer, signature })

				// Leaflet gives a Marker a tab stop and a Path nothing, so this is the
				// only way a Sector is reachable without a mouse (issue #25).
				//
				// The element exists here because the persistent group joined the map
				// in mounted(), before the first draw: `_initPath` runs the moment a
				// layer is added to an on-map group, so getElement() answers the path
				// as soon as addLayer returns.
				//
				// Nothing to unbind when a layer leaves: makeOperable binds to the
				// element, the element leaves the DOM with its layer, and a layer is
				// built and bound exactly once — a changed shape gets a NEW layer,
				// never a patched one. Do not add a teardown for it.
				makeOperable(layer.getElement?.(), feature.name, select)
			})
		},

		/**
		 * Turn on drawing and snapping.
		 *
		 * Only the line and polygon tools are offered. Geoman brings a whole toolbar —
		 * circles, rectangles, cut, rotate — and every one of those is a shape the
		 * Registry has no meaning for. Deleting is off too: retiring is how a record
		 * leaves the map (ADR-0005), and a rubbish-bin button beside it would be a
		 * second, silent way that skips the history.
		 */
		setUpDrawing() {
			this.map.pm.setLang('es')
			// Snapping is what makes adjacent sectores share an exact edge instead of
			// leaving slivers between them. It works against whatever vector layers
			// are on the map, so it will cover the Unidad Vecinal boundaries too once
			// they are imported — they are Features drawn by drawShapes like any other.
			this.map.pm.setGlobalOptions({
				snappable: true,
				snapDistance: 20,
				allowSelfIntersection: false,
			})
			// No Geoman toolbar: «Agregar ▾» and «Medir» arm the tools they need.

			// Geoman's own layer is dropped and the shape comes back as the draft
			// layer, drawn from the geometry the parent now holds. One round trip
			// instead of two layers to keep in step — and if the parent refuses the
			// draft, nothing is left stranded on the map.
			this.map.pm.Draw.createNewDrawInstance(MEASURE, 'Polygon')
			this.map.on('pm:drawstart', ({ workingLayer }) => {
				workingLayer.on('pm:vertexadded pm:vertexremoved', () => this.$emit('measure', workingLayer.toGeoJSON()))
			})
			this.map.on('pm:create', ({ shape, layer }) => {
				// The closed ring stays on the map until measuring ends.
				if (shape === MEASURE) {
					this.measuredLayer = layer
					this.ringClosed = true
					this.$emit('measure', layer.toGeoJSON())
					return
				}
				const geometry = layer.toGeoJSON().geometry
				layer.remove()
				this.$emit('draw', geometry)
			})
		},

		/** Start a drawing, or start it over with no points. */
		armDraw() {
			this.$emit('measure', null)
			this.map.pm.enableDraw(this.drawTool)
		},

		/** The hint bar's «Deshacer último punto». */
		undoPoint() {
			const draw = this.map.pm.Draw[this.drawTool]
			// Geoman ends the drawing when its first point goes: start it over instead.
			if (draw._layer.getLatLngs().length <= 1) {
				draw.disable()
				this.armDraw()
				return
			}
			draw._removeLastVertex()
		},

		/** The hint bar's «Terminar»: Geoman answers with `pm:create`. */
		finishDrawing() {
			this.map.pm.Draw[this.drawTool]._finishShape()
		},

		/** The Boundary features in view, faint and unclickable, for Geoman to snap to (#319). */
		async drawBoundaryFeatures() {
			const asked = ++this.boundaryReads
			const view = this.map.getBounds()
			try {
				const { data } = await axios.get(generateUrl('/apps/territorio/boundaries'), {
					params: { south: view.getSouth(), west: view.getWest(), north: view.getNorth(), east: view.getEast() },
				})
				if (asked !== this.boundaryReads) {
					return
				}
				this.boundaryLayer?.remove()
				this.boundaryLayer = L.geoJSON(data.features.map(({ geometry }) => geometry), {
					style: { className: 'territorio-map__boundary', weight: 2 },
					interactive: false,
				}).addTo(this.map)
			} catch (exception) {
				// Drawing works without them: only the snapping to Boundary features is missing.
				safeError('could not load the Boundary features', exception)
			}
		},

		removeBoundaryFeatures() {
			this.boundaryReads++
			this.boundaryLayer?.remove()
			this.boundaryLayer = null
		},

		/**
		 * The new Place's pin (#315), outside the clusters, in the look of a
		 * selected record's. Dropped, it hands its coordinate on as a map click
		 * does, so placing's guard decides for both.
		 */
		drawDraftPin() {
			this.draftPinLayer?.remove()
			this.draftPinLayer = null
			if (this.draftPin === null) {
				return
			}

			const [lon, lat] = this.draftPin.coordinates
			this.draftPinLayer = L.marker([lat, lon], {
				icon: this.iconFor({ id: this.selectedId, subcategoryId: this.draftSubcategoryId }),
				draggable: true,
				snapIgnore: true,
			}).on('dragend', ({ target }) => {
				const dropped = target.getLatLng()
				this.emitMapClick({ lat: dropped.lat, lon: dropped.lng })
			}).addTo(this.map)
			this.draftPinLayer.getElement().classList.add('territorio-draft-pin')
		},

		/** The OpenStreetMap result gone to: a place's pin and card, or a street's mark. A click goes through pin and mark, to the map. */
		async drawFound() {
			this.foundLayer?.remove()
			this.foundLayer = null
			if (this.found === null) {
				return
			}

			if (this.found.street) {
				this.foundLayer = L.polyline(this.found.line, {
					className: 'territorio-found-street',
					weight: 10,
					opacity: 0.75,
					interactive: false,
					snapIgnore: true,
				}).addTo(this.map)
				return
			}

			const place = [this.found.lat, this.found.lon]
			const pin = L.marker(place, {
				icon: L.divIcon({
					className: 'territorio-found-pin',
					html: `<svg viewBox="0 0 24 24"><path d="${mdiMapMarker}" /></svg>`,
					iconSize: [PIN_DOT_SIZE, PIN_DOT_SIZE],
				}),
				interactive: false,
				keyboard: false,
				snapIgnore: true,
			})
			const card = L.popup(place, {
				content: this.foundCardContent,
				className: 'territorio-found-card',
				offset: [0, -PIN_DOT_SIZE / 4],
				minWidth: 200,
				maxWidth: 240,
				// It stays until it is closed, and leaves the moving to panToLocation().
				closeButton: false,
				closeOnClick: false,
				closeOnEscapeKey: false,
				autoClose: false,
				autoPan: false,
			})
			this.foundLayer = L.layerGroup([pin, card]).addTo(this.map)
			// Measured again once the template has filled it.
			await this.$nextTick()
			card.update()
		},

		/**
		 * Draw the open draft's shape, dashed, its vertices draggable while the
		 * draft is editable.
		 *
		 * The layer is built fresh every time rather than kept and patched, so
		 * there is exactly one draft layer with exactly one set of handlers on it —
		 * a layer adopted twice would report every drag twice.
		 */
		drawDraft() {
			// Unbind BEFORE removing, or the layer reports its shape on the way
			// out and hands it to whatever draft is open by then.
			//
			// Geoman binds `remove` to `disable()` (leaflet-geoman.js:13837), and
			// `disable()` fires `pm:update` when a vertex was dragged
			// (:13850, guarded by `_layerEdited`). So closing Sector A after
			// dragging one of its vertices ran report(A) during teardown, emitted
			// `reshape` with A's polygon, and App.vue wrote it onto the draft that
			// had already become record B — which then saved B with A's geometry,
			// silently, because save() prefers a drawn shape over typed
			// coordinates. It also poisoned `reported`, swallowing the next real
			// redraw.
			this.draftLayer?.off('pm:edit pm:update')
			this.draftLayer?.remove()
			this.draftLayer = null

			if (this.draftGeometry === null || this.map === null) {
				return
			}

			// Only read, it lets a click through to the records drawn below it: it lies above them all.
			const layer = L.GeoJSON.geometryToLayer(this.draftGeometry, { interactive: this.draftEditable }).addTo(this.map)
			// Drawn as what it IS, not as what is being done to it. A new polygon is
			// filed as nothing yet and reads as figure — the definition of curated
			// (CONTEXT.md) — but an opened Unidad Vecinal is on this layer too, and
			// it stays ground (#21).
			layer.setStyle(shapeStyle(this.draftSlug, this.draftColour ?? UNKNOWN_COLOUR, true))
			// And labelled as what it IS too, for the same reason: a text node and
			// the same options drawShapes would have used, so an open division keeps
			// the permanent centroid label its neighbours are still showing. Empty
			// for a polygon being drawn, which has no name yet — `bindTooltip` on an
			// empty node draws nothing, and `labelOptions` answers `{}` for anything
			// that is not a division anyway.
			if (this.draftName !== '') {
				layer.bindTooltip(document.createTextNode(this.draftName), labelOptions(this.draftSlug))
			}
			// Never for an opened Unidad Vecinal: it has no «Editar» (#316), as the
			// clinic only reads it (CONTEXT.md).
			if (this.draftEditable) {
				// A dragged midpoint adds a vertex and a clicked vertex goes (#319), never below the
				// fewest a Route or a Zone needs.
				layer.pm.enable({
					allowSelfIntersection: false,
					removeVertexOn: 'click',
					removeLayerBelowMinVertexCount: false,
					// The click a dragged midpoint ends with is not a click on the point it became.
					removeVertexValidation: ({ marker }) => !marker._dragging,
				})
				// pm:edit covers a dragged vertex, pm:update the end of a move.
				layer.on('pm:edit pm:update', () => this.report(layer))
			}
			this.draftLayer = layer
		},

		/**
		 * The locate control's notices arrive here; the template above draws them.
		 *
		 * @param root0
		 * @param root0.text
		 * @param root0.type
		 */
		onLocateNotice({ text, type }) {
			this.locateNotice = text
			this.locateNoticeType = type
		},

		report(layer) {
			const geometry = layer.toGeoJSON().geometry
			this.reported = JSON.stringify(geometry)
			this.$emit('reshape', geometry)
		},

		/**
		 * Hide the Unidad Vecinal labels at a zoom where they would not fit.
		 *
		 * A class on the map container rather than binding and unbinding tooltips:
		 * the answer to ~50-100 labels is cartography (marks.js), and rebuilding
		 * layers on every zoom is exactly the window the four workarounds in this
		 * file exist to keep shut. CSS already knows how to hide something.
		 *
		 * ponytail: every ground label is still built and repositioned while it is
		 * hidden — a comuna of a hundred Unidades Vecinales is a hundred divs
		 * Leaflet moves on each zoom. Bind them on crossing the threshold instead
		 * if a real catastro makes this stutter.
		 */
		updateGroundLabels() {
			this.map.getContainer().classList.toggle(
				'territorio-map__canvas--far',
				!showsGroundLabels(this.map.getZoom()),
			)
		},

		/**
		 * A record's pin: the pure markup+size comes from pins.js (L1-32) and this
		 * wraps it in the one Leaflet shape — the builders answer markup so the js
		 * suite can reach them, and `L.divIcon` stays here, beside the map. The
		 * anchor is derived from the size the builder answers, per the
		 * CLUSTER_DISC lesson below: a mark resized without its anchor draws every
		 * marker off its coordinate in silence.
		 *
		 * @param feature
		 */
		iconFor(feature) {
			const category = this.subcategories.get(feature.subcategoryId)
			const { html, size } = pinIcon({
				colour: colourOf(feature, this.subcategories),
				glyph: glyphFor(category?.categorySlug, category?.categoryGlyph),
				selected: feature.id === this.selectedId,
				approximate: isApproximate(feature),
			})

			return L.divIcon({
				className: 'territorio-pin',
				html,
				iconSize: [size, size],
				iconAnchor: [size / 2, size / 2],
			})
		},

		/**
		 * What a cluster bubble says: the Categories under it, and the count.
		 *
		 * Not the size. markercluster's own icon buckets on `getChildCount()`
		 * into three hues, so green meant «Deporte y recreación» at one zoom and
		 * "more than 100 records" at the next — one channel carrying two
		 * unrelated meanings, on a map where hue is the channel that groups
		 * Categories (ADR-0013). The count is written in the middle in the
		 * theme's own ink, which is where it always was and the reason hue never
		 * needed to carry it.
		 *
		 * A ring segmented by Category rather than the majority glyph: a majority
		 * glyph cannot tell a cluster of one Category from a mixed one, which is
		 * the criterion #22 is judged on. `@kalisio/leaflet.donutcluster` does
		 * this in 459 lines and an undeclared `window._`; this is the hook
		 * markercluster already offered.
		 *
		 * The colours are escaped for the same reason the pin's is: a Category
		 * colour is something a person typed into a picker, and this is an HTML
		 * string, not a DOM node.
		 *
		 * @param cluster
		 */
		clusterIconFor(cluster) {
			// Like a pin: a drawn point never snaps to a bubble.
			cluster.options.snapIgnore = true

			// Read straight off the marker, with no fallback: `drawMarkers` is the
			// only thing that adds a marker to this group and it hangs `territorio`
			// on every one, so a marker without it is a state this component owns
			// outright. A `??` here would have stood in for a bug it cannot happen
			// without, and would have drawn a plausible bubble over it.
			const members = cluster.getAllChildMarkers().map((marker) => marker.options.territorio)
			const { html } = clusterIcon(members, cluster.getChildCount())

			return L.divIcon({
				className: 'territorio-cluster',
				html,
				// 36, where a pin is 26: a bubble has to read as more than one
				// record before the count inside it is read at all. Written here
				// and in the stylesheet, so the gate measures what was drawn
				// against `CLUSTER_DISC` and derives this anchor from that same
				// measurement — #37's lesson, that a mark resized without its
				// anchor draws every marker off its coordinate in silence.
				iconSize: [36, 36],
				iconAnchor: [18, 18],
			})
		},

		/** Tell the list what the map shows: the View's extent (#313). */
		emitExtent() {
			// Hidden behind Tabla or Análisis the map has no size: the list keeps the last View.
			const { x, y } = this.map.getSize()
			if (x === 0 || y === 0) {
				return
			}
			const shown = this.map.getBounds()
			this.$emit('extent', { south: shown.getSouth(), west: shown.getWest(), north: shown.getNorth(), east: shown.getEast() })
		},

		/**
		 * Smoothly pan and zoom to a specific coordinate (used by Omnibox and FeatureDetail).
		 *
		 * @param {number} lat Latitude
		 * @param {number} lon Longitude
		 * @param {number} [zoom] Target zoom level
		 */
		panToLocation(lat, lon, zoom = 17) {
			if (this.map === null || lat === undefined || lon === undefined) {
				return
			}
			// Re-measure first: the map may have just come back from `v-show`.
			this.map.invalidateSize()
			this.map.flyTo([lat, lon], Math.max(this.map.getZoom(), zoom), {
				animate: true,
				duration: 0.8,
			})
		},

		/**
		 * Fit the map viewport to a bounding box (e.g. from an OSM street or polygon).
		 *
		 * @param {Array | object} bounds Bounding box representation [[south, west], [north, east]] or Leaflet LatLngBounds
		 */
		fitStreetBounds(bounds) {
			if (this.map === null || !bounds) {
				return
			}
			this.map.invalidateSize()
			// No closer than 17: a pasaje fitted to its own box would zoom to a house.
			this.map.fitBounds(bounds, {
				maxZoom: 17,
				padding: [48, 48],
				animate: true,
				duration: 0.8,
			})
		},
	},
}
</script>

<style scoped lang="scss">
.territorio-map__canvas :deep(.territorio-map__boundary) {
	stroke: var(--color-text-maxcontrast);
	stroke-opacity: 0.6;
}

.territorio-map {
	position: relative;
	display: flex;
	flex-direction: column;
	height: 100%;
	width: 100%;

	&__notice {
		margin: 12px 12px 0;
		flex: 0 0 auto;
	}

	&__canvas {
		flex: 1 1 auto;
		min-height: 0;
	}
}
</style>

<style lang="scss">
/* Not scoped: Leaflet builds these elements itself, outside Vue's tree. */

/*
 * The basemap recedes, so that what the clinic drew reads as figure over it
 * (docs/design/map-legibility.md § 2). One line and no plugin.
 *
 * `saturate` and not `grayscale` or `brightness`: the CSS saturate matrix is
 * luminance-preserving, so every contrast ratio § 2 measured against a tile —
 * the Unidad Vecinal hairline at 1.35–1.49:1, the Sector wash at 3.04:1 — still
 * holds after it. A brightness filter would move all of them at once.
 */
.leaflet-tile-pane {
	filter: saturate(0.55);
}

/*
 * A label sits ON a tile, and the tile is raster OpenStreetMap in BOTH themes.
 * So its inks are the tile's (TILE_INKS in marks.js), never Nextcloud
 * variables. Label colour follows the tile (map-legibility § 2).
 *
 * Qualified with .leaflet-tooltip rather than left alone, so this wins over
 * Leaflet's own tooltip rules whichever order the bundler emits them in.
 */
.leaflet-tooltip.territorio-label {
	background: var(--territorio-label-plate);
	border: none;
	box-shadow: none;
	color: var(--territorio-label-ink);
	font-size: 0.8rem;
	font-weight: 600;
	padding: 1px 5px;
}

.leaflet-tooltip.territorio-label--custom {
	border: 1px solid var(--territorio-label-edge);
	border-radius: 0;
}

.leaflet-tooltip.territorio-label--custom::before {
	content: 'Área: ';
	position: static;
	border: 0;
	margin: 0;
}

/* Ground: quieter than the Sector above it, and no plate behind it — a hundred
   white boxes would be the noise the figure/ground rule is removing. */
.leaflet-tooltip.territorio-label--ground {
	background: none;
	color: var(--territorio-ground-ink);
	font-size: 0.75rem;
	font-weight: 400;
}

/* Below the zoom where a Unidad Vecinal is wide enough to hold its name, fifty
   of them at once are a sheet of text rather than a map. See marks.js. */
.territorio-map__canvas--far .territorio-label--ground {
	display: none;
}

/*
 * One ring, worn by the two things this map singles out: the shape the keyboard
 * is on, and the pin that is selected. The theme's own primary element colour,
 * so it flips with the theme instead of being a fixed colour that only works in
 * one; the hex is the fallback for a theme that does not set the variable. Only
 * the offsets differ, so only the offsets are written twice.
 */
$focus-ring: 3px solid var(--color-primary-element, #0b6bcb);

/*
 * The ring every pin dot and cluster bubble wears against the basemap. One
 * fixed dark ink (TILE_INKS in marks.js), not a theme variable: the tiles are
 * light in both themes — §2's label rule (docs/design/map-legibility.md) binds
 * a ring sitting on those tiles as surely as a label — and the white this
 * replaces measured 1.15–1.69:1 against them, under the 3:1 contour floor of
 * WCAG 1.4.11 in both themes. The ink clears 11.18:1 at its floor (raster
 * water) and 3:1 over every legal fill — measured, not asserted, by
 * tools/ramp-check.py, which fails if this declaration, its ink or its
 * wearers drift.
 */
$pin-ring: 2px solid var(--territorio-pin-ring);

/*
 * Where the keyboard currently is, on a map made of shapes a mouse could always
 * find and nothing else could (issue #25).
 *
 * `:focus-visible` rather than `:focus`, so a shape a person clicked does not
 * also grow a ring. The offset is what keeps it off the shape's own stroke: a
 * Sector is drawn in a Category colour chosen by the clinic, and a ring sitting
 * directly on it could be the same colour as the line underneath.
 */
.leaflet-interactive:focus-visible {
	outline: $focus-ring;
	outline-offset: 2px;
}

.territorio-pin__dot {
	display: flex;
	align-items: center;
	justify-content: center;
	/*
	 * Written onto the element by `iconFor()` from `PIN_DOT_SIZE` — which is
	 * where the measurement and the reason for it are (marks.js).
	 *
	 * No fallback value. `iconFor()` is the only thing that builds a
	 * `.territorio-pin__dot`, so a missing property is not a pin drawn slightly
	 * wrong, it is this component having stopped building its own markup — and a
	 * dot that silently kept its old size would hide that from the browser gate,
	 * which measures the rendered box.
	 */
	width: var(--territorio-pin);
	height: var(--territorio-pin);
	border-radius: 50%;
	border: $pin-ring;
	box-shadow: 0 1px 3px var(--color-box-shadow);

	/*
	 * White (TILE_INKS in marks.js), and not a theme variable. The ramp was
	 * validated against white specifically — every Category clears 3:1 against it (WCAG 1.4.11,
	 * tools/ramp-check.py) — and the dot's fill is a data colour that does not
	 * change with the theme, so a glyph that did would stop clearing on one of
	 * them. The mark's own size comes from `PIN_GLYPH_SIZE` (marks.js), which
	 * #46's picker previews at; the ring stays, because it is what keeps a dot
	 * off fill-vs-tint contrast over a tinted Sector
	 * (docs/design/map-legibility.md §1.2).
	 */
	svg {
		width: var(--territorio-pin-mark);
		height: var(--territorio-pin-mark);
		fill: var(--territorio-pin-glyph);
		flex: 0 0 auto;
	}

	&--selected {
		outline: $focus-ring;
		outline-offset: 1px;
	}

	/*
	 * «Roughly here» (#23). The ring is already round every pin, so this costs
	 * no footprint at all — which is what settled it against a halo and an edge
	 * badge, with #37 simultaneously raising the pin to 26px and La Florida
	 * holding ~865 places.
	 *
	 * A dash and not an opacity: opacity is hue and alpha, which is the one
	 * channel a dichromacy takes away and the one this map already overloads
	 * (ADR-0013). A dash is a pattern, it survives both themes because the ring
	 * is one fixed dark ink on a basemap that is light in both themes (§2's
	 * label rule), and it already means exactly this across the app — the app
	 * is not asserting this precisely (ADR-0015), as a Unidad Vecinal's hairline
	 * does.
	 */
	&--approximate {
		border-style: dashed;
	}
}

/* The OpenStreetMap place gone to: dashed and hollow, so that it is not taken for one of the Registry's. */
.territorio-found-pin {
	display: flex;
	align-items: center;
	justify-content: center;
	box-sizing: border-box;
	border: 2px dashed var(--color-primary-element);
	border-radius: 50%;
	background: var(--color-main-background);

	svg {
		width: 16px;
		height: 16px;
		fill: var(--color-primary-element);
	}
}

/* Its card in the theme's colours: Leaflet paints its popups white. */
.leaflet-popup.territorio-found-card {
	.leaflet-popup-content-wrapper,
	.leaflet-popup-tip {
		background: var(--color-main-background);
		color: var(--color-main-text);
	}

	.leaflet-popup-content {
		margin: 8px 8px 12px 14px;
		font-family: var(--font-face);
		font-size: var(--default-font-size);
	}
}

.territorio-found-card__body {
	display: flex;
	align-items: center;
	justify-content: space-between;
	gap: 8px;
}

.territorio-found-card__add {
	margin-top: 8px;
}

/* The OpenStreetMap street gone to, in the same colour as a place's pin. */
.territorio-found-street {
	stroke: var(--color-primary-element);
}

/* Paper is the Registry's. */
@media print {
	.territorio-found-street,
	.territorio-found-pin,
	.territorio-found-card {
		display: none !important;
	}
}

/*
 * A cluster says which Categories are under it, never how many (#22).
 *
 * markercluster's own icon buckets on `getChildCount()` into three hues, so
 * green meant «Deporte y recreación» at one zoom and "over 100 records" at the
 * next. `MarkerCluster.Default.css` — which is nothing but those buckets — is
 * therefore not imported, and `iconCreateFunction` builds this instead.
 */
.territorio-cluster__ring {
	display: flex;
	align-items: center;
	justify-content: center;
	/*
	 * 36px against the pin's 26px: a bubble has to read as more than one record
	 * before anybody reads the number in it. The conic gradient paints the whole
	 * disc and the count below covers the middle, leaving a 4px band of Category
	 * — (36 - 2·2 border - 24 count) / 2. The gate measures that subtraction on
	 * the rendered bubble, so whichever of the three moves, the band going is
	 * what goes red.
	 */
	width: 36px;
	height: 36px;
	border-radius: 50%;
	border: $pin-ring;
	box-shadow: 0 1px 3px var(--color-box-shadow);

	/* The same dash, for the same reason, when any record under it is approximate. */
	&--approximate {
		border-style: dashed;
	}
}

.territorio-cluster__count {
	display: flex;
	align-items: center;
	justify-content: center;
	width: 24px;
	height: 24px;
	border-radius: 50%;
	/*
	 * The theme's own ink on the theme's own paper, which is the pair that is
	 * guaranteed readable in both themes — and is not a hue that could be read
	 * as a Category. This is where the count always was; hue never needed to
	 * carry it, which is the whole of the defect.
	 */
	background: var(--color-main-background, #fff);
	color: var(--color-main-text, #222);
	font-size: 0.8rem;
	font-weight: 600;
	line-height: 1;
	/* Lining, tabular figures: 8 and 88 must not jump in a 24px disc. */
	font-variant-numeric: tabular-nums lining-nums;
}
</style>
