<script setup lang="ts">
import { Menu } from 'lucide-vue-next'
import { useNavigationOverlay } from '@/composables/useNavigationOverlay'

defineProps<{
  title: string
  code: string
}>()

const { openMobileNavigation } = useNavigationOverlay()
</script>

<template>
  <header class="page-header">
    <div class="page-header__inner">
      <div class="page-header__left">
        <button
          type="button"
          class="page-menu-button"
          aria-label="打开导航菜单"
          @click="openMobileNavigation"
        >
          <Menu :size="18" :stroke-width="1.9" />
        </button>
        <span class="page-header__accent" aria-hidden="true" />
        <h1 class="page-header__title">{{ title }}</h1>
      </div>
      <p class="page-header__code">{{ code }}</p>
    </div>
  </header>
</template>

<style scoped>
.page-header {
  flex-shrink: 0;
  padding: 13px 0 11px;
  border-bottom: 1px solid #e4e6ef;
  background: #f6f7fb;
}

.page-header__inner {
  display: flex;
  width: 100%;
  max-width: 1500px;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin: 0 auto;
  padding: 0 28px;
}

.page-header__left {
  display: flex;
  min-width: 0;
  align-items: center;
  gap: 10px;
}

.page-header__accent {
  width: 3px;
  height: 21px;
  flex-shrink: 0;
  border-radius: 999px;
  background: #6366f1;
}

.page-header__title {
  margin: 0;
  color: #242438;
  font-size: 20px;
  font-weight: 600;
  line-height: 1.25;
  letter-spacing: -0.025em;
  white-space: nowrap;
}

.page-header__code {
  margin: 0;
  color: #a6a9ba;
  font-size: 10.5px;
  font-weight: 500;
  line-height: 1;
  letter-spacing: 0.02em;
  white-space: nowrap;
}

.page-menu-button {
  display: none;
  width: 32px;
  height: 32px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border: 1px solid #dfe2ee;
  border-radius: 9px;
  background: rgba(255, 255, 255, 0.66);
  color: #60657c;
  outline: none;
  transition: background-color 150ms ease, border-color 150ms ease, color 150ms ease;
}

.page-menu-button:hover {
  border-color: #cfd3e7;
  background: #ffffff;
  color: #242438;
}

.page-menu-button:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.32);
}

@media (max-width: 1179px) {
  .page-header__inner {
    padding: 0 24px;
  }

  .page-menu-button {
    display: flex;
  }
}

@media (max-width: 639px) {
  .page-header {
    padding: 11px 0 10px;
  }

  .page-header__inner {
    gap: 10px;
    padding: 0 16px;
  }

  .page-header__left {
    gap: 9px;
  }

  .page-header__accent {
    height: 20px;
  }

  .page-header__title {
    font-size: 19px;
  }

  .page-header__code {
    font-size: 9.5px;
  }
}
</style>
