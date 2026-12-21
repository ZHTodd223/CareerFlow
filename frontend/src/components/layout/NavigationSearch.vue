<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowDown, ArrowUp, CornerDownLeft, Search, SearchX } from 'lucide-vue-next'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { useNavigationOverlay } from '@/composables/useNavigationOverlay'
import { allNavigationItems, type NavigationEntry } from '@/data/navigation'
import { navigationIconMap } from '@/lib/icons'

const router = useRouter()
const { isSearchOpen, setNavigationSearchOpen } = useNavigationOverlay()
const query = ref('')
const activeIndex = ref(0)
const inputRef = ref<HTMLInputElement | null>(null)
const resultsRef = ref<HTMLDivElement | null>(null)

const filteredItems = computed<NavigationEntry[]>(() => {
  const tokens = query.value.trim().toLowerCase().split(/\s+/).filter(Boolean)
  if (tokens.length === 0) return allNavigationItems
  return allNavigationItems.filter((item) => {
    const haystack = `${item.label} ${item.groupLabel} ${item.keywords.join(' ')}`.toLowerCase()
    return tokens.every((token) => haystack.includes(token))
  })
})

watch(isSearchOpen, async (open) => {
  if (!open) return
  query.value = ''
  activeIndex.value = 0
  await nextTick()
  inputRef.value?.focus()
})

watch(query, () => {
  activeIndex.value = 0
})

watch(filteredItems, (items) => {
  if (activeIndex.value >= items.length) {
    activeIndex.value = Math.max(0, items.length - 1)
  }
})

function closeSearch() {
  setNavigationSearchOpen(false)
}

function focusSearchInput(event: Event) {
  event.preventDefault()
  inputRef.value?.focus()
}

function selectItem(item: NavigationEntry) {
  closeSearch()
  void router.push(item.to)
}

function scrollActiveIntoView() {
  void nextTick(() => {
    const active = resultsRef.value?.querySelector<HTMLElement>(`[data-result-index="${activeIndex.value}"]`)
    active?.scrollIntoView({ block: 'nearest' })
  })
}

function handleKeydown(event: KeyboardEvent) {
  if (event.isComposing) return
  const count = filteredItems.value.length
  if (count === 0) return

  if (event.key === 'ArrowDown') {
    event.preventDefault()
    activeIndex.value = (activeIndex.value + 1) % count
    scrollActiveIntoView()
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    activeIndex.value = (activeIndex.value - 1 + count) % count
    scrollActiveIntoView()
  } else if (event.key === 'Home') {
    event.preventDefault()
    activeIndex.value = 0
    scrollActiveIntoView()
  } else if (event.key === 'End') {
    event.preventDefault()
    activeIndex.value = count - 1
    scrollActiveIntoView()
  } else if (event.key === 'Enter') {
    event.preventDefault()
    const item = filteredItems.value[activeIndex.value]
    if (item) selectItem(item)
  }
}
</script>

<template>
  <Dialog :open="isSearchOpen" @update:open="setNavigationSearchOpen">
    <DialogContent
      class="search-dialog top-[9vh] translate-y-0 overflow-hidden sm:top-[13vh]"
      show-close-button
      @open-auto-focus="focusSearchInput"
      @keydown="handleKeydown"
    >
      <DialogTitle class="sr-only">快速导航</DialogTitle>
      <DialogDescription class="sr-only">搜索并跳转到 OfferPilot 中的页面。</DialogDescription>

      <div class="search-dialog__input-row">
        <Search :size="17" :stroke-width="1.9" class="shrink-0 text-[#8e92a9]" aria-hidden="true" />
        <input
          ref="inputRef"
          v-model="query"
          type="text"
          class="search-dialog__input"
          placeholder="搜索页面或功能…"
          aria-label="搜索页面或功能"
          aria-controls="navigation-search-results"
          :aria-activedescendant="filteredItems.length > 0 ? `navigation-search-option-${activeIndex}` : undefined"
          autocomplete="off"
          spellcheck="false"
        />
        <button type="button" class="search-dialog__esc" aria-label="关闭搜索" @click="closeSearch">Esc</button>
      </div>

      <div id="navigation-search-results" ref="resultsRef" class="search-dialog__results">
        <ul v-if="filteredItems.length > 0" class="search-dialog__list" role="listbox" aria-label="导航搜索结果">
          <li v-for="(item, index) in filteredItems" :key="item.to">
            <button
              :id="`navigation-search-option-${index}`"
              type="button"
              role="option"
              class="search-result"
              :class="{ 'is-active': activeIndex === index }"
              :aria-selected="activeIndex === index"
              :data-result-index="index"
              @mouseenter="activeIndex = index"
              @click="selectItem(item)"
            >
              <span class="search-result__icon">
                <component :is="navigationIconMap[item.icon]" :size="17" :stroke-width="1.8" aria-hidden="true" />
              </span>
              <span class="min-w-0 flex-1 text-left">
                <span class="block truncate text-[13px] font-medium leading-[1.4]">{{ item.label }}</span>
                <span class="mt-0.5 block truncate text-[11px] leading-none text-[#686c83]">{{ item.groupLabel }}</span>
              </span>
              <span v-if="activeIndex === index" class="search-result__open flex shrink-0 items-center gap-1 text-[10.5px] font-medium text-[#575bd8]">
                打开 <CornerDownLeft :size="11" aria-hidden="true" />
              </span>
            </button>
          </li>
        </ul>

        <div v-else class="search-dialog__empty">
          <span class="flex h-10 w-10 items-center justify-center rounded-[11px] bg-[#F3F4FA] text-[#9A9EB4]">
            <SearchX :size="19" :stroke-width="1.7" aria-hidden="true" />
          </span>
          <p class="mt-3 text-[13px] font-medium text-[#3d3f57]">没有找到相关页面</p>
          <p class="mt-1 text-[11.5px] text-[#686c83]">试试“简历”“面试”或“设置”</p>
        </div>
      </div>

      <div class="search-dialog__footer">
        <span class="search-dialog__hint"><ArrowUp :size="11" /><ArrowDown :size="11" /> 选择</span>
        <span class="search-dialog__hint"><CornerDownLeft :size="11" /> 打开</span>
        <span class="search-dialog__hint">Esc 关闭</span>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.search-dialog__input-row {
  display: flex;
  align-items: center;
  gap: 11px;
  padding: 0 44px 0 16px;
  height: 54px;
  border-bottom: 1px solid #eef0f5;
}

.search-dialog__input {
  min-width: 0;
  flex: 1;
  border: 0;
  background: transparent;
  color: #242438;
  font-family: inherit;
  font-size: 14px;
  line-height: 1.5;
  outline: none;
}

.search-dialog__input::placeholder {
  color: #686c83;
  opacity: 1;
}

.search-dialog__esc {
  flex-shrink: 0;
  padding: 4px 6px;
  border: 1px solid #e3e5ef;
  border-radius: 5px;
  background: #fafbfe;
  color: #686c83;
  font-family: inherit;
  font-size: 10px;
  font-weight: 600;
  line-height: 1;
}

.search-dialog__esc:hover {
  background: #f1f2f8;
  color: #4c5068;
}

.search-dialog__results {
  max-height: min(360px, 45vh);
  overflow-y: auto;
  padding: 7px;
  scrollbar-width: thin;
  scrollbar-color: #dcdfec transparent;
}

.search-dialog__list {
  margin: 0;
  padding: 0;
  list-style: none;
}

.search-result {
  display: flex;
  width: 100%;
  align-items: center;
  gap: 11px;
  padding: 8px 10px;
  border-radius: 9px;
  color: #5e6278;
  transition: background-color 100ms ease, color 100ms ease;
  outline: none;
}

.search-result.is-active {
  background: #f1f3ff;
  color: #242438;
}

.search-result:focus-visible {
  box-shadow: inset 0 0 0 2px rgba(99, 102, 241, 0.34);
}

.search-result__icon {
  display: flex;
  width: 32px;
  height: 32px;
  flex-shrink: 0;
  align-items: center;
  justify-content: center;
  border: 1px solid #eceef6;
  border-radius: 9px;
  background: #ffffff;
  color: #686c83;
}

.search-result.is-active .search-result__icon {
  border-color: #dfe2ff;
  color: #565acc;
}

.search-dialog__empty {
  display: flex;
  min-height: 176px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 18px;
  text-align: center;
}

.search-dialog__footer {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 10px 16px;
  border-top: 1px solid #eef0f5;
  background: #fcfcfe;
}

.search-dialog__hint {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #686c83;
  font-size: 10.5px;
  line-height: 1;
}

/* Pure touch devices do not show keyboard shortcut hints. */
@media (hover: none) and (pointer: coarse) {
  .search-dialog__esc,
  .search-result__open,
  .search-dialog__footer {
    display: none;
  }
}

</style>
