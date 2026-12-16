<!--
  - SPDX-FileCopyrightText: 2026 APS Conecta
  - SPDX-License-Identifier: AGPL-3.0-or-later
-->
<template>
	<form class="territorio-print-form" @submit.prevent="$emit('print')">
		<NcTextField
			:modelValue="modelValue.title"
			label="Título"
			@update:modelValue="set('title', $event)" />

		<fieldset v-for="choice in CHOICES" :key="choice.key" class="territorio-print-form__choice">
			<legend>{{ choice.legend }}</legend>
			<NcCheckboxRadioSwitch
				v-for="option in choice.options"
				:key="option.size"
				:modelValue="modelValue[choice.key]"
				:value="option.size"
				:name="`territorio-print-${choice.key}`"
				type="radio"
				@update:modelValue="set(choice.key, $event)">
				{{ option.label }}
			</NcCheckboxRadioSwitch>
		</fieldset>

		<p>Incluye leyenda, escala, norte y fecha.</p>

		<NcButton type="submit" variant="primary">
			Imprimir
		</NcButton>
	</form>
</template>

<script>
import NcButton from '@nextcloud/vue/components/NcButton'
import NcCheckboxRadioSwitch from '@nextcloud/vue/components/NcCheckboxRadioSwitch'
import NcTextField from '@nextcloud/vue/components/NcTextField'

/** «Papel»'s sheets, each by its CSS `@page` keyword and its portrait width and height. */
const PAPERS = [
	{ size: 'letter', label: 'Carta', width: '8.5in', height: '11in' },
	{ size: 'legal', label: 'Legal', width: '8.5in', height: '14in' },
	{ size: 'A4', label: 'A4', width: '210mm', height: '297mm' },
]

/** The sheet's margin on every side. */
const MARGIN = '10mm'

/** «Papel» and «Orientación», each option by its CSS `@page` keyword. */
const CHOICES = [
	{ key: 'paper', legend: 'Papel', options: PAPERS },
	{
		key: 'orientation',
		legend: 'Orientación',
		options: [
			{ size: 'landscape', label: 'Horizontal' },
			{ size: 'portrait', label: 'Vertical' },
		],
	},
]

/**
 * «Imprimir» (#323): the title, paper and orientation of the printed map. Its button
 * emits `print`; App.vue lays the map out for the sheet, draws the print header and
 * footer and asks the browser to print, and this form's `@page` rule sizes the sheet
 * while it is open.
 */
export default {
	name: 'PrintForm',

	components: { NcButton, NcCheckboxRadioSwitch, NcTextField },

	props: {
		/** `{ title, paper, orientation }`, paper and orientation as CSS `@page` keywords. */
		modelValue: { type: Object, required: true },
	},

	emits: ['update:modelValue', 'print'],

	setup() {
		return { CHOICES }
	},

	computed: {
		/** The sheet's width and height, as «Papel» and «Orientación» give them. */
		sheet() {
			const { width, height } = PAPERS.find((paper) => paper.size === this.modelValue.paper)
			return this.modelValue.orientation === 'landscape' ? [height, width] : [width, height]
		},

		/**
		 * The `@page` rule that sizes the printed sheet, and the sheet's size less its
		 * margin, `--territorio-sheet-width` and `--territorio-sheet-height`, which App.vue
		 * lays the map out in before it prints.
		 */
		pageRule() {
			const [width, height] = this.sheet
			return `@page { size: ${width} ${height}; margin: ${MARGIN}; }`
				+ ` :root { --territorio-sheet-width: calc(${width} - 2 * ${MARGIN});`
				+ ` --territorio-sheet-height: calc(${height} - 2 * ${MARGIN}); }`
		},
	},

	watch: {
		pageRule(rule) {
			this.pageStyle.textContent = rule
		},
	},

	created() {
		// Off `data()`, like TerritorioMap's Leaflet handles: a DOM node needs no reactivity.
		this.pageStyle = document.head.appendChild(document.createElement('style'))
		this.pageStyle.textContent = this.pageRule
	},

	beforeUnmount() {
		this.pageStyle.remove()
	},

	methods: {
		set(key, value) {
			this.$emit('update:modelValue', { ...this.modelValue, [key]: value })
		},
	},
}
</script>

<style scoped>
.territorio-print-form {
	display: flex;
	flex-direction: column;
	gap: 12px;
	padding: 12px;
}

.territorio-print-form__choice {
	border: 0;
	padding: 0;
	margin: 0;
}

.territorio-print-form__choice legend {
	font-weight: bold;
}
</style>
