<!--
  - SPDX-FileCopyrightText: 2026 APS Conecta
  - SPDX-License-Identifier: AGPL-3.0-or-later
-->
<template>
	<!-- On a phone the navigation opens from this ☰: in the search box on Mapa, in the header of Tabla and Análisis (#324). -->
	<NcButton
		v-if="phone"
		class="territorio-menu"
		variant="tertiary"
		aria-label="Abrir navegación"
		@click="emit('toggle-navigation', { open: true })">
		<template #icon>
			<NcIconSvgWrapper :path="mdiMenu" />
		</template>
	</NcButton>
</template>

<script>
import { mdiMenu } from '@mdi/js'
import { emit } from '@nextcloud/event-bus'
import { useIsSmallMobile } from '@nextcloud/vue/composables/useIsMobile'
import NcButton from '@nextcloud/vue/components/NcButton'
import NcIconSvgWrapper from '@nextcloud/vue/components/NcIconSvgWrapper'

export default {
	name: 'MenuButton',

	components: { NcButton, NcIconSvgWrapper },

	setup() {
		return { emit, mdiMenu, phone: useIsSmallMobile() }
	},
}
</script>
