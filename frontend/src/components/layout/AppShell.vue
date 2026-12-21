<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, watch } from 'vue'
import { RouterView, useRoute } from 'vue-router'
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@/components/ui/sheet'
import { useNavigationOverlay } from '@/composables/useNavigationOverlay'
import AppSidebar from './AppSidebar.vue'
import NavigationSearch from './NavigationSearch.vue'
import PageHeader from './PageHeader.vue'
import SidebarNavigation from './SidebarNavigation.vue'

const route = useRoute()
const {
  isMobileNavOpen,
  setMobileNavigationOpen,
  closeMobileNavigation,
  openNavigationSearch,
} = useNavigationOverlay()

const pageTitle = computed(() => String(route.meta.title ?? '求职工作台'))
const pageCode = computed(() => String(route.meta.code ?? 'Overview / 01'))
const isFullHeightView = computed(() => Boolean(route.meta.fullHeight))

function handleGlobalKeydown(event: KeyboardEvent) {
  if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k') {
    event.preventDefault()
    openNavigationSearch()
  }
}

onMounted(() => {
  window.addEventListener('keydown', handleGlobalKeydown)
})

onBeforeUnmount(() => {
  window.removeEventListener('keydown', handleGlobalKeydown)
})

watch(
  () => route.fullPath,
  () => {
    closeMobileNavigation()
  },
)
</script>

<template>
  <div class="app-shell">
    <div class="desktop-sidebar">
      <AppSidebar />
    </div>

    <div class="app-main" :class="{ 'app-main--fixed': isFullHeightView }">
      <PageHeader :title="pageTitle" :code="pageCode" />
      <RouterView />
    </div>

    <Sheet :open="isMobileNavOpen" @update:open="setMobileNavigationOpen">
      <SheetContent side="left">
        <SheetTitle class="sr-only">导航菜单</SheetTitle>
        <SheetDescription class="sr-only">使用 OfferPilot 的主导航切换页面。</SheetDescription>
        <SidebarNavigation :collapsed="false" :mobile="true" @navigate="closeMobileNavigation" />
      </SheetContent>
    </Sheet>

    <NavigationSearch />
  </div>
</template>

<style scoped>
.app-shell {
  display: flex;
  min-height: 100dvh;
  background: #f6f7fb;
  color: #242438;
}

.desktop-sidebar {
  display: none;
}

.app-main {
  display: flex;
  min-width: 0;
  min-height: 100dvh;
  flex: 1 1 0%;
  flex-direction: column;
}

.app-main--fixed {
  height: 100dvh;
  min-height: 0;
  overflow: hidden;
}

@media (min-width: 1180px) {
  .desktop-sidebar {
    display: block;
  }
}
</style>
