<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { History, PanelLeftClose, PanelLeftOpen, Pencil, Plus, Search, SearchX, Trash2, X } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { filterConversations, groupConversationsByRecency } from '@/services/assistant'
import type { AssistantConversation } from '@/types/assistant'

const props = withDefaults(defineProps<{
  conversations: AssistantConversation[]
  activeConversationId: string
  now: Date
  collapsed?: boolean
  mobile?: boolean
  loading?: boolean
}>(), {
  collapsed: false,
  mobile: false,
  loading: false,
})

const emit = defineEmits<{
  select: [id: string]
  create: []
  rename: [id: string, title: string]
  remove: [id: string]
  toggleCollapse: []
}>()

const searchQuery = ref('')
const filteredConversations = computed(() => filterConversations(props.conversations, searchQuery.value))
const groups = computed(() => groupConversationsByRecency(filteredConversations.value, props.now))
const isCollapsedView = computed(() => props.collapsed && !props.mobile)

const renameOpen = ref(false)
const renameTarget = ref<AssistantConversation | null>(null)
const renameValue = ref('')
const renameInputRef = ref<InstanceType<typeof Input> | null>(null)

const deleteOpen = ref(false)
const deleteTarget = ref<AssistantConversation | null>(null)

function clearSearch() {
  searchQuery.value = ''
}

function focusRenameInput() {
  renameInputRef.value?.focus()
  renameInputRef.value?.select()
}

function handleRenameAutoFocus(event: Event) {
  event.preventDefault()
  void nextTick(focusRenameInput)
}

function openRename(conversation: AssistantConversation) {
  renameTarget.value = conversation
  renameValue.value = conversation.title
  renameOpen.value = true
}

function saveRename() {
  const target = renameTarget.value
  const title = renameValue.value.trim()
  if (!target || !title) return
  emit('rename', target.id, title)
  renameOpen.value = false
}

function openDelete(conversation: AssistantConversation) {
  deleteTarget.value = conversation
  deleteOpen.value = true
}

function confirmDelete() {
  const target = deleteTarget.value
  if (!target) return
  emit('remove', target.id)
  deleteOpen.value = false
}
</script>

<template>
  <div class="history-panel" :class="{ 'is-mobile': mobile }">
    <template v-if="isCollapsedView">
      <div class="history-rail" aria-label="历史对话栏已折叠">
        <Tooltip>
          <TooltipTrigger as-child>
            <button type="button" class="history-rail__button is-primary" aria-label="新建对话" @click="emit('create')">
              <Plus :size="17" :stroke-width="2" aria-hidden="true" />
            </button>
          </TooltipTrigger>
          <TooltipContent side="right">新建对话</TooltipContent>
        </Tooltip>
        <Tooltip>
          <TooltipTrigger as-child>
            <button type="button" class="history-rail__button" aria-label="展开历史对话" @click="emit('toggleCollapse')">
              <PanelLeftOpen :size="17" :stroke-width="1.8" aria-hidden="true" />
            </button>
          </TooltipTrigger>
          <TooltipContent side="right">展开历史对话</TooltipContent>
        </Tooltip>
      </div>
    </template>

    <template v-else>
      <div class="history-header">
        <div class="history-title-row">
          <h2 class="history-title">历史对话</h2>
          <Tooltip v-if="!mobile">
            <TooltipTrigger as-child>
              <button type="button" class="history-collapse" aria-label="收起历史对话" @click="emit('toggleCollapse')">
                <PanelLeftClose :size="16" :stroke-width="1.8" aria-hidden="true" />
              </button>
            </TooltipTrigger>
            <TooltipContent side="right">收起历史对话</TooltipContent>
          </Tooltip>
        </div>

        <Button class="new-chat-button" @click="emit('create')">
          <Plus :size="15" :stroke-width="2" aria-hidden="true" />
          <span>新建对话</span>
        </Button>

        <div class="history-search">
          <Search :size="14" :stroke-width="1.9" class="history-search__icon" aria-hidden="true" />
          <Input
            v-model="searchQuery"
            class="history-search__input"
            placeholder="搜索历史对话"
            aria-label="搜索历史对话"
            autocomplete="off"
          />
          <button v-if="searchQuery" type="button" class="history-search__clear" aria-label="清除搜索" @click="clearSearch">
            <X :size="12" :stroke-width="2" aria-hidden="true" />
          </button>
        </div>
      </div>

      <div class="history-scroll">
        <div v-if="loading" class="history-empty">
          <p class="history-empty__title">正在加载历史对话…</p>
          <p class="history-empty__text">会话历史来自本地后端存储。</p>
        </div>
        <template v-else-if="groups.length > 0">
          <section v-for="group in groups" :key="group.id" class="history-group" :aria-label="group.label">
            <div class="history-group__heading">
              <h3 class="history-group__label">{{ group.label }}</h3>
              <span class="history-group__count">{{ group.conversations.length }}</span>
            </div>
            <div class="history-items">
              <div
                v-for="conversation in group.conversations"
                :key="conversation.id"
                class="history-item"
                :class="{ 'is-active': conversation.id === activeConversationId }"
              >
                <button
                  type="button"
                  class="history-item__select"
                  :aria-current="conversation.id === activeConversationId ? 'page' : undefined"
                  @click="emit('select', conversation.id)"
                >
                  <History :size="14" :stroke-width="1.8" class="history-item__icon" aria-hidden="true" />
                  <span class="history-item__title">{{ conversation.title }}</span>
                </button>
                <div class="history-item__actions">
                  <Tooltip>
                    <TooltipTrigger as-child>
                      <button type="button" class="history-item__action" :aria-label="`重命名 ${conversation.title}`" @click="openRename(conversation)">
                        <Pencil :size="12" :stroke-width="1.8" aria-hidden="true" />
                      </button>
                    </TooltipTrigger>
                    <TooltipContent side="top">重命名</TooltipContent>
                  </Tooltip>
                  <Tooltip>
                    <TooltipTrigger as-child>
                      <button type="button" class="history-item__action is-danger" :aria-label="`删除 ${conversation.title}`" @click="openDelete(conversation)">
                        <Trash2 :size="12" :stroke-width="1.8" aria-hidden="true" />
                      </button>
                    </TooltipTrigger>
                    <TooltipContent side="top">删除</TooltipContent>
                  </Tooltip>
                </div>
              </div>
            </div>
          </section>
        </template>

        <div v-else class="history-empty">
          <span class="history-empty__icon" aria-hidden="true">
            <SearchX :size="18" :stroke-width="1.7" />
          </span>
          <p class="history-empty__title">没有找到匹配的对话</p>
          <p class="history-empty__text">试试更短的关键词，或清除搜索条件。</p>
          <Button variant="outline" size="sm" class="mt-3 h-8 rounded-[8px] text-[11.5px]" @click="clearSearch">清除搜索</Button>
        </div>
      </div>
    </template>

    <Dialog :open="renameOpen" @update:open="renameOpen = $event">
      <DialogContent show-close-button class="max-w-[420px] rounded-[14px] p-0" @open-auto-focus="handleRenameAutoFocus">
        <DialogTitle class="sr-only">重命名对话</DialogTitle>
        <DialogDescription class="sr-only">为历史对话设置新的名称。</DialogDescription>
        <form class="history-dialog" @submit.prevent="saveRename">
          <h3 class="history-dialog__title">重命名对话</h3>
          <p class="history-dialog__description">给这段对话设置一个更容易识别的名称。</p>
          <label for="history-rename-input" class="history-dialog__label">对话名称</label>
          <Input
            id="history-rename-input"
            ref="renameInputRef"
            v-model="renameValue"
            maxlength="40"
            placeholder="输入对话名称"
            autocomplete="off"
          />
          <div class="history-dialog__actions">
            <Button type="button" variant="outline" class="h-9 rounded-[9px] px-4 text-[12.5px]" @click="renameOpen = false">取消</Button>
            <Button type="submit" class="h-9 rounded-[9px] px-4 text-[12.5px]" :disabled="!renameValue.trim()">保存名称</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>

    <Dialog :open="deleteOpen" @update:open="deleteOpen = $event">
      <DialogContent show-close-button class="max-w-[430px] rounded-[14px] p-0">
        <DialogTitle class="sr-only">删除对话确认</DialogTitle>
        <DialogDescription class="sr-only">确认后会删除这段对话及其中的状态。</DialogDescription>
        <div class="history-dialog">
          <span class="history-dialog__danger-icon" aria-hidden="true"><Trash2 :size="18" :stroke-width="1.8" /></span>
          <h3 class="history-dialog__title">删除这段对话？</h3>
          <p class="history-dialog__description">
            将删除「{{ deleteTarget?.title }}」及其中的消息、工具状态与授权记录。此操作无法撤销。
          </p>
          <div class="history-dialog__actions">
            <Button type="button" variant="outline" class="h-9 rounded-[9px] px-4 text-[12.5px]" @click="deleteOpen = false">取消</Button>
            <Button type="button" class="delete-confirm-button h-9 rounded-[9px] px-4 text-[12.5px]" @click="confirmDelete">删除对话</Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  </div>
</template>

<style scoped>
.history-panel {
  display: flex;
  height: 100%;
  min-height: 0;
  flex-direction: column;
  background: #fafbfd;
}

.history-header {
  flex-shrink: 0;
  padding: 16px 14px 10px;
}

.is-mobile .history-header {
  padding-top: 18px;
  padding-right: 46px;
}

.history-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  min-height: 24px;
  margin-bottom: 11px;
}

.history-title {
  margin: 0;
  color: #30324c;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.01em;
}

.history-collapse {
  display: flex;
  width: 26px;
  height: 26px;
  align-items: center;
  justify-content: center;
  border-radius: 7px;
  background: transparent;
  color: #686c83;
  outline: none;
  transition: background-color 150ms ease, color 150ms ease;
}

.history-collapse:hover {
  background: #edf0f7;
  color: #343752;
}

.history-collapse:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3);
}

.new-chat-button {
  width: 100%;
  height: 38px;
  gap: 7px;
  border-radius: 10px;
  font-size: 12.5px;
  font-weight: 600;
  box-shadow: 0 4px 12px rgba(99, 102, 241, 0.17);
}

.history-search {
  position: relative;
  margin-top: 10px;
}

.history-search__icon {
  position: absolute;
  top: 50%;
  left: 10px;
  z-index: 1;
  color: #686c83;
  pointer-events: none;
  transform: translateY(-50%);
}

.history-search__input {
  height: 34px;
  padding: 0 30px 0 31px;
  border-color: #e5e7f1;
  border-radius: 9px;
  background: #ffffff;
  box-shadow: 0 1px 2px rgba(36, 36, 56, 0.025);
  font-size: 12px;
}

.history-search__input:focus {
  border-color: #b9bef3;
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1);
}

.history-search__clear {
  position: absolute;
  top: 50%;
  right: 7px;
  display: flex;
  width: 20px;
  height: 20px;
  align-items: center;
  justify-content: center;
  border-radius: 5px;
  color: #686c83;
  transform: translateY(-50%);
  outline: none;
}

.history-search__clear:hover {
  background: #eef0f7;
  color: #343752;
}

.history-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 4px 9px 18px;
  scrollbar-width: thin;
  scrollbar-color: #dcdfec transparent;
}

.history-group + .history-group {
  margin-top: 15px;
}

.history-group__heading {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 7px;
  margin-bottom: 5px;
}

.history-group__label {
  margin: 0;
  color: #686c83;
  font-size: 10.5px;
  font-weight: 600;
  line-height: 1.5;
}

.history-group__count {
  color: #686c83;
  font-size: 10px;
  line-height: 1;
}

.history-items {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.history-item {
  position: relative;
  display: flex;
  min-height: 36px;
  align-items: center;
  gap: 2px;
  padding: 0 4px 0 0;
  border-radius: 9px;
  transition: background-color 150ms ease;
}

.history-item:hover {
  background: #f1f3f9;
}

.history-item.is-active {
  background: #eceeff;
}

.history-item.is-active::before {
  position: absolute;
  top: 8px;
  bottom: 8px;
  left: 0;
  width: 3px;
  border-radius: 0 3px 3px 0;
  background: #6366f1;
  content: "";
}

.history-item__select {
  display: flex;
  min-width: 0;
  height: 36px;
  flex: 1;
  align-items: center;
  gap: 8px;
  padding: 0 7px 0 9px;
  border-radius: 9px;
  background: transparent;
  color: #5b6079;
  font-family: inherit;
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.3;
  text-align: left;
  outline: none;
}

.history-item.is-active .history-item__select {
  color: #4f54c8;
  font-weight: 600;
}

.history-item__select:focus-visible {
  box-shadow: inset 0 0 0 2px rgba(99, 102, 241, 0.34);
}

.history-item__icon {
  flex-shrink: 0;
  color: #7f839c;
}

.history-item.is-active .history-item__icon {
  color: #565acc;
}

.history-item__title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.history-item__actions {
  display: flex;
  flex-shrink: 0;
  align-items: center;
  gap: 1px;
  opacity: 0;
  transition: opacity 150ms ease;
}

.history-item:hover .history-item__actions,
.history-item:focus-within .history-item__actions {
  opacity: 1;
}

.history-item__action {
  display: flex;
  width: 24px;
  height: 24px;
  align-items: center;
  justify-content: center;
  border-radius: 6px;
  color: #686c83;
  outline: none;
}

.history-item__action:hover {
  background: #ffffff;
  color: #4f54c8;
}

.history-item__action.is-danger:hover {
  color: #9b3f4b;
}

.history-item__action:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.3);
}

.history-empty {
  display: flex;
  min-height: 190px;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  padding: 18px 12px;
  text-align: center;
}

.history-empty__icon {
  display: flex;
  width: 36px;
  height: 36px;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
  background: #eef0f8;
  color: #686c83;
}

.history-empty__title {
  margin: 10px 0 0;
  color: #383b57;
  font-size: 12.5px;
  font-weight: 500;
  line-height: 1.5;
}

.history-empty__text {
  margin: 3px 0 0;
  color: #686c83;
  font-size: 11.5px;
  line-height: 1.6;
}

.history-rail {
  display: flex;
  height: 100%;
  flex-direction: column;
  align-items: center;
  gap: 8px;
  padding: 16px 7px;
}

.history-rail__button {
  display: flex;
  width: 36px;
  height: 36px;
  align-items: center;
  justify-content: center;
  border-radius: 10px;
  background: transparent;
  color: #686c83;
  outline: none;
  transition: background-color 150ms ease, color 150ms ease;
}

.history-rail__button:hover {
  background: #eef1f8;
  color: #3c3f5d;
}

.history-rail__button.is-primary {
  background: #6366f1;
  color: #ffffff;
  box-shadow: 0 4px 11px rgba(99, 102, 241, 0.2);
}

.history-rail__button.is-primary:hover {
  background: #5558e3;
  color: #ffffff;
}

.history-rail__button:focus-visible {
  box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.34);
}

.history-dialog {
  padding: 22px 22px 19px;
}

.history-dialog__title {
  margin: 0;
  padding-right: 20px;
  color: #242438;
  font-size: 16px;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.015em;
}

.history-dialog__description {
  margin: 7px 0 0;
  color: #686c83;
  font-size: 12px;
  line-height: 1.7;
}

.history-dialog__label {
  display: block;
  margin: 17px 0 6px;
  color: #444863;
  font-size: 11.5px;
  font-weight: 500;
}

.history-dialog__actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 19px;
}

.history-dialog__danger-icon {
  display: flex;
  width: 38px;
  height: 38px;
  align-items: center;
  justify-content: center;
  margin-bottom: 13px;
  border-radius: 11px;
  background: #ffecef;
  color: #9b3f4b;
}

.history-dialog__danger-icon + .history-dialog__title {
  padding-right: 0;
}

.delete-confirm-button {
  background: #b84757;
  color: #ffffff;
  box-shadow: 0 3px 10px rgba(155, 63, 75, 0.16);
}

.delete-confirm-button:hover {
  background: #a53d4c;
}

@media (hover: none) and (pointer: coarse) {
  .history-item__actions {
    opacity: 1;
  }
}

@media (max-width: 639px) {
  .history-dialog {
    padding: 20px 18px 17px;
  }
}

@media (prefers-reduced-motion: reduce) {
  .history-collapse,
  .history-item,
  .history-item__actions,
  .history-rail__button {
    transition: none;
  }
}
</style>
