<script setup lang="ts">
import { useSidebar } from '@/composables/useSidebar'
import SidebarNavigation from './SidebarNavigation.vue'

const { collapsed, toggleSidebar } = useSidebar()
</script>

<template>
  <aside class="app-sidebar" :class="{ 'is-collapsed': collapsed }" aria-label="公共侧边栏">
    <SidebarNavigation :collapsed="collapsed" @collapse="toggleSidebar" />
  </aside>
</template>

<style scoped>
.app-sidebar {
  position: sticky;
  top: 0;
  z-index: 30;
  width: 232px;
  height: 100dvh;
  flex: 0 0 auto;
  overflow: hidden;
  border-right: 1px solid #e7e9f2;
  background: #fbfbfd;
  transition: width 220ms cubic-bezier(0.22, 0.8, 0.36, 1);
}

.app-sidebar.is-collapsed {
  width: 76px;
}

@media (prefers-reduced-motion: reduce) {
  .app-sidebar {
    transition: none;
  }
}
</style>
