<script setup lang="ts">
import { computed } from 'vue'
import { RouterLink, useRoute } from 'vue-router'
import { PanelLeftClose, PanelLeftOpen, Search, Settings } from 'lucide-vue-next'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { useNavigationOverlay } from '@/composables/useNavigationOverlay'
import { navigationGroups, settingsNavigationItem } from '@/data/navigation'
import { navigationIconMap } from '@/lib/icons'

const props = withDefaults(defineProps<{
  collapsed?: boolean
  mobile?: boolean
}>(), {
  collapsed: false,
  mobile: false,
})

const emit = defineEmits<{
  navigate: []
  collapse: []
}>()

const route = useRoute()
const { openNavigationSearch } = useNavigationOverlay()
const isCollapsed = computed(() => props.collapsed && !props.mobile)
const shortcutLabel = typeof navigator !== 'undefined' && /Mac|iPhone|iPad|iPod/i.test(navigator.userAgent) ? '⌘ K' : 'Ctrl K'

function isActive(path: string): boolean {
  if (path === '/') return route.path === '/'
  return route.path === path || route.path.startsWith(`${path}/`)
}
</script>

<template>
  <div class="sidebar-inner" :class="{ 'is-collapsed': isCollapsed, 'is-mobile': mobile }">
    <div class="sidebar-brand-area">
      <Tooltip v-if="isCollapsed">
        <TooltipTrigger as-child>
          <RouterLink
            to="/"
            class="brand-link brand-link--compact"
            aria-label="OfferPilot 个人求职助手，返回求职工作台"
            @click="emit('navigate')"
          >
            <span class="brand-compact" aria-hidden="true">
              <span class="text-[#242438]">O</span><span class="text-[#6366F1]">P</span>
            </span>
          </RouterLink>
        </TooltipTrigger>
        <TooltipContent side="right">OfferPilot · 个人求职助手</TooltipContent>
      </Tooltip>

      <RouterLink
        v-else
        to="/"
        class="brand-link"
        aria-label="OfferPilot 个人求职助手，返回求职工作台"
        @click="emit('navigate')"
      >
        <span class="brand-word"><span class="text-[#242438]">Offer</span><span class="text-[#6366F1]">Pilot</span></span>
        <span class="brand-tagline">个人求职助手</span>
      </RouterLink>
    </div>

    <div class="sidebar-search">
      <Tooltip v-if="isCollapsed">
        <TooltipTrigger as-child>
          <button
            type="button"
            class="search-button search-button--compact"
            aria-label="快速导航"
            @click="openNavigationSearch"
          >
            <Search :size="16" :stroke-width="1.9" />
          </button>
        </TooltipTrigger>
        <TooltipContent side="right">快速导航 · {{ shortcutLabel }}</TooltipContent>
      </Tooltip>

      <button v-else type="button" class="search-button" aria-label="打开快速导航搜索" @click="openNavigationSearch">
        <Search :size="14" :stroke-width="1.9" />
        <span>快速导航</span>
        <kbd>{{ shortcutLabel }}</kbd>
      </button>
    </div>

    <nav class="sidebar-nav" aria-label="主导航">
      <div v-for="group in navigationGroups" :key="group.id" class="nav-group">
        <p v-if="!isCollapsed" class="nav-group-label">{{ group.label }}</p>
        <ul class="nav-list">
          <li v-for="item in group.items" :key="item.to">
            <Tooltip v-if="isCollapsed">
              <TooltipTrigger as-child>
                <RouterLink
                  :to="item.to"
                  class="sidebar-link"
                  :class="{ 'is-active': isActive(item.to) }"
                  :aria-current="isActive(item.to) ? 'page' : undefined"
                  :aria-label="item.label"
                  @click="emit('navigate')"
                >
                  <span class="sidebar-link-icon">
                    <component :is="navigationIconMap[item.icon]" :size="18" :stroke-width="isActive(item.to) ? 2.1 : 1.8" aria-hidden="true" />
                  </span>
                </RouterLink>
              </TooltipTrigger>
              <TooltipContent side="right">{{ item.label }}</TooltipContent>
            </Tooltip>

            <RouterLink
              v-else
              :to="item.to"
              class="sidebar-link"
              :class="{ 'is-active': isActive(item.to) }"
              :aria-current="isActive(item.to) ? 'page' : undefined"
              @click="emit('navigate')"
            >
              <span class="sidebar-link-icon">
                <component :is="navigationIconMap[item.icon]" :size="17" :stroke-width="isActive(item.to) ? 2.1 : 1.8" aria-hidden="true" />
              </span>
              <span>{{ item.label }}</span>
            </RouterLink>
          </li>
        </ul>
      </div>
    </nav>

    <div class="sidebar-footer">
      <Tooltip v-if="isCollapsed">
        <TooltipTrigger as-child>
          <RouterLink
            :to="settingsNavigationItem.to"
            class="sidebar-link"
            :class="{ 'is-active': isActive(settingsNavigationItem.to) }"
            :aria-current="isActive(settingsNavigationItem.to) ? 'page' : undefined"
            :aria-label="settingsNavigationItem.label"
            @click="emit('navigate')"
          >
            <span class="sidebar-link-icon">
              <Settings :size="18" :stroke-width="isActive(settingsNavigationItem.to) ? 2.1 : 1.8" aria-hidden="true" />
            </span>
          </RouterLink>
        </TooltipTrigger>
        <TooltipContent side="right">{{ settingsNavigationItem.label }}</TooltipContent>
      </Tooltip>

      <RouterLink
        v-else
        :to="settingsNavigationItem.to"
        class="sidebar-link"
        :class="{ 'is-active': isActive(settingsNavigationItem.to) }"
        :aria-current="isActive(settingsNavigationItem.to) ? 'page' : undefined"
        @click="emit('navigate')"
      >
        <span class="sidebar-link-icon">
          <Settings :size="16" :stroke-width="isActive(settingsNavigationItem.to) ? 2.1 : 1.8" aria-hidden="true" />
        </span>
        <span>{{ settingsNavigationItem.label }}</span>
      </RouterLink>

      <Tooltip v-if="!mobile">
        <TooltipTrigger as-child>
          <button
            type="button"
            class="collapse-button"
            :aria-label="isCollapsed ? '展开侧栏' : '收起侧栏'"
            @click="emit('collapse')"
          >
            <PanelLeftOpen v-if="isCollapsed" :size="18" :stroke-width="1.8" />
            <PanelLeftClose v-else :size="16" :stroke-width="1.8" />
          </button>
        </TooltipTrigger>
        <TooltipContent side="right">{{ isCollapsed ? '展开侧栏' : '收起侧栏' }}</TooltipContent>
      </Tooltip>
    </div>
  </div>
</template>

<style scoped>
.sidebar-inner {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
  padding: 18px 12px 12px;
}

.sidebar-brand-area {
  flex-shrink: 0;
  padding: 0 6px 16px;
}

.brand-link {
  display: flex;
  width: max-content;
  max-width: 100%;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  border-radius: 8px;
  text-decoration: none;
  outline: none;
}

.brand-link:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.35);
}

.brand-word {
  font-size: 24px;
  font-weight: 700;
  line-height: 1.1;
  letter-spacing: -0.045em;
}

.brand-tagline {
  padding-left: 1px;
  color: #686c83;
  font-size: 10.5px;
  line-height: 1.4;
  letter-spacing: 0.12em;
}

.brand-link--compact {
  width: 44px;
  height: 44px;
  align-items: center;
  justify-content: center;
  margin-left: 2px;
}

.brand-compact {
  font-size: 22px;
  font-weight: 700;
  line-height: 1;
  letter-spacing: -0.06em;
}

.sidebar-search {
  flex-shrink: 0;
  padding: 0 2px 14px;
}

.search-button {
  display: flex;
  width: 100%;
  height: 34px;
  align-items: center;
  gap: 8px;
  padding: 0 10px;
  border: 1px solid #e8e9f2;
  border-radius: 9px;
  background: #f3f4f9;
  color: #686c83;
  font-size: 11.5px;
  line-height: 1;
  transition: background-color 150ms ease, border-color 150ms ease, color 150ms ease;
}

.search-button:hover {
  border-color: #dddfeb;
  background: #f8f8fc;
  color: #5f6378;
}

.search-button:focus-visible {
  outline: none;
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.32);
}

.search-button kbd {
  margin-left: auto;
  padding: 3px 5px;
  border: 1px solid #e5e6ef;
  border-radius: 5px;
  background: #ffffff;
  color: #666a82;
  font-family: inherit;
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.02em;
}

.search-button--compact {
  width: 44px;
  height: 38px;
  justify-content: center;
  margin: 0 auto;
  padding: 0;
  border-color: transparent;
  background: transparent;
}

.search-button--compact:hover {
  border-color: transparent;
  background: #f0f1f8;
}

.sidebar-nav {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 2px 0 8px;
  scrollbar-width: thin;
  scrollbar-color: #dcdfec transparent;
}

.nav-group + .nav-group {
  margin-top: 17px;
}

.nav-group-label {
  margin: 0 0 7px;
  padding: 0 9px;
  color: #686c83;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: 0.08em;
}

.nav-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.sidebar-link {
  position: relative;
  display: flex;
  width: 100%;
  height: 35px;
  align-items: center;
  gap: 10px;
  padding: 0 10px;
  border-radius: 9px;
  color: #6c7085;
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1;
  text-decoration: none;
  outline: none;
  transition: background-color 150ms ease, color 150ms ease;
}

.sidebar-link:hover {
  background: #f2f3f8;
  color: #34354f;
}

.sidebar-link:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.32);
}

.sidebar-link.is-active {
  background: #eceeff;
  color: #565acc;
  font-weight: 600;
}

.sidebar-link.is-active::before {
  position: absolute;
  top: 8px;
  bottom: 8px;
  left: 0;
  width: 3px;
  border-radius: 0 3px 3px 0;
  background: #6366f1;
  content: "";
}

.sidebar-link-icon {
  display: flex;
  width: 18px;
  height: 18px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
}

.sidebar-footer {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: 4px;
  padding-top: 10px;
  border-top: 1px solid #eceef4;
}

.sidebar-footer .sidebar-link {
  height: 34px;
  flex: 1;
  min-width: 0;
}

.collapse-button {
  display: flex;
  width: 34px;
  height: 34px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border-radius: 9px;
  background: transparent;
  color: #8e92a6;
  outline: none;
  transition: background-color 150ms ease, color 150ms ease;
}

.collapse-button:hover {
  background: #f0f1f8;
  color: #4a4d65;
}

.collapse-button:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.32);
}

.is-collapsed .sidebar-brand-area {
  padding-right: 0;
  padding-left: 0;
}

.is-collapsed .sidebar-search {
  padding-right: 0;
  padding-left: 0;
}

.is-collapsed .sidebar-nav {
  padding-top: 4px;
}

.is-collapsed .nav-group + .nav-group {
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px solid #eceef4;
}

.is-collapsed .sidebar-link {
  width: 42px;
  height: 38px;
  justify-content: center;
  margin: 0 auto;
  padding: 0;
}

.is-collapsed .sidebar-link.is-active::before {
  top: 9px;
  bottom: 9px;
}

.is-collapsed .sidebar-footer {
  flex-direction: column;
  gap: 5px;
  padding-top: 9px;
}

.is-collapsed .sidebar-footer .sidebar-link {
  flex: 0 0 auto;
}

.is-collapsed .collapse-button {
  margin: 0 auto;
}

@media (hover: none) and (pointer: coarse) {
  .search-button kbd {
    display: none;
  }
}

@media (max-width: 400px) {
  .sidebar-inner {
    padding-top: 16px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .sidebar-link,
  .search-button,
  .collapse-button {
    transition: none;
  }
}
</style>
