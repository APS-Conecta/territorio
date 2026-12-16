<template>
	<div
		class="territorio-taxonomy-drawer"
		role="dialog"
		aria-modal="true"
		aria-label="Administrar Taxonomía y Capas">
		<div class="territorio-taxonomy-drawer__overlay" @click="$emit('close')" />
		<div class="territorio-taxonomy-drawer__panel">
			<div class="territorio-taxonomy-drawer__header">
				<div class="territorio-taxonomy-drawer__title">
					<h3>Taxonomía y Capas</h3>
				</div>
				<NcButton
					class="territorio-taxonomy-drawer__close"
					variant="tertiary"
					title="Cerrar panel de taxonomía"
					aria-label="Cerrar"
					@click="$emit('close')">
					<template #icon>
						<NcIconSvgWrapper :path="mdiClose" />
					</template>
				</NcButton>
			</div>
			<div class="territorio-taxonomy-drawer__body">
				<CapasPanel
					:taxonomy="taxonomy"
					:error="error"
					:notice="notice"
					@clearTaxonomyMessage="$emit('clearTaxonomyMessage')"
					@rename="$emit('rename', $event)"
					@addCategory="$emit('addCategory', $event)"
					@addSubcategory="$emit('addSubcategory', $event)"
					@remove="$emit('remove', $event)"
					@chooseGlyph="$emit('chooseGlyph', $event)" />
			</div>
		</div>
	</div>
</template>

<script>
import { mdiClose } from '@mdi/js'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'
import CapasPanel from './CapasPanel.vue'

export default {
	name: 'TaxonomyDrawer',

	components: { CapasPanel, NcButton, NcIconSvgWrapper },

	props: {
		taxonomy: { type: Array, required: true },
		error: { type: String, default: '' },
		notice: { type: String, default: '' },
	},

	emits: [
		'close',
		'clearTaxonomyMessage',
		'rename',
		'addCategory',
		'addSubcategory',
		'remove',
		'chooseGlyph',
	],

	setup() {
		return { mdiClose }
	},
}
</script>

<style scoped>
.territorio-taxonomy-drawer {
	position: fixed;
	inset: 0;
	z-index: 2000;
	display: flex;
	justify-content: flex-end;
}

.territorio-taxonomy-drawer__overlay {
	position: absolute;
	inset: 0;
	background: var(--color-box-shadow);
	animation: fadeIn 0.2s ease;
}

.territorio-taxonomy-drawer__panel {
	position: relative;
	width: 380px;
	max-width: 90vw;
	height: 100%;
	background: var(--color-main-background);
	box-shadow: -4px 0 16px var(--color-box-shadow);
	display: flex;
	flex-direction: column;
	z-index: 1;
	animation: slideLeft 0.25s ease;
}

.territorio-taxonomy-drawer__header {
	display: flex;
	align-items: center;
	justify-content: space-between;
	padding: 16px 20px;
	border-bottom: 1px solid var(--color-border);
}

.territorio-taxonomy-drawer__title h3 {
	margin: 0;
	font-size: calc(var(--default-font-size) * 1.1);
	font-weight: 600;
	color: var(--color-main-text);
}

.territorio-taxonomy-drawer__body {
	flex: 1;
	overflow-y: auto;
	padding: 12px 16px 32px;
}

@keyframes fadeIn {
	from { opacity: 0; }
	to { opacity: 1; }
}

@keyframes slideLeft {
	from { transform: translateX(100%); }
	to { transform: translateX(0); }
}
</style>
