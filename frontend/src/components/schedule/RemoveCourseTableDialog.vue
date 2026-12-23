<script setup lang="ts">
import { ref } from 'vue'
import { CircleAlert, LoaderCircle, Trash2, TriangleAlert } from 'lucide-vue-next'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import type { CourseTable } from '@/types/schedule'

const props = defineProps<{
  open: boolean
  table: CourseTable
  busy: boolean
  error: string
}>()

const emit = defineEmits<{ close: []; confirm: [] }>()
const acknowledged = ref(false)

function requestClose(): void {
  if (!props.busy) emit('close')
}

function confirm(): void {
  if (!props.busy && acknowledged.value) emit('confirm')
}
</script>

<template>
  <Dialog :open="open" @update:open="(value) => { if (!value) requestClose() }">
    <DialogContent show-close-button class="sched-dialog max-w-[520px]" data-testid="remove-course-table-dialog">
      <div class="sched-dialog-head">
        <span class="sched-dialog-icon !bg-[#FFF1EF] !text-[#B44545]"><Trash2 :size="18" /></span>
        <div class="min-w-0 flex-1">
          <DialogTitle class="sched-dialog-title">移除课程表</DialogTitle>
          <DialogDescription class="sched-dialog-desc">此操作只移除课程表及其生成的课程日程，不会删除面试、笔试或其它日程。</DialogDescription>
        </div>
      </div>
      <div class="sched-dialog-body">
        <div class="target-box">
          <span>待移除的课程表</span>
          <strong>{{ table.term_name }}</strong>
          <p>修订 {{ table.revision }} · {{ table.schedule_item_count }} 个课程日程 · 共 {{ table.entries.length }} 条课程行</p>
        </div>
        <p class="sched-warning"><TriangleAlert :size="13" class="mr-1 inline align-[-2px]" />移除后不可撤销；如需再次使用课程表，需要重新导入或手动录入并确认。当前生效的其它日程与规划任务不受影响。</p>
        <label class="sched-check">
          <input v-model="acknowledged" type="checkbox" data-testid="remove-course-table-checkbox" :disabled="busy" />
          <span>我已知悉并将移除该课程表，同时删除由它生成的 {{ table.schedule_item_count }} 个课程日程。</span>
        </label>
        <p v-if="error" class="sched-error" role="alert"><CircleAlert :size="14" class="mt-0.5 shrink-0" /><span>{{ error }}</span></p>
      </div>
      <div class="sched-dialog-foot">
        <Button variant="outline" :disabled="busy" @click="requestClose">取消</Button>
        <Button
          class="!bg-[#C24141] !shadow-none hover:!bg-[#A83737]"
          data-testid="remove-course-table-confirm"
          :disabled="busy || !acknowledged"
          @click="confirm"
        >
          <LoaderCircle v-if="busy" :size="14" class="sched-spin" />
          {{ busy ? '正在移除…' : '确认移除课程表' }}
        </Button>
      </div>
    </DialogContent>
  </Dialog>
</template>

<style scoped>
.target-box { padding: 10px 12px; border: 1px solid #e6e8f1; border-radius: 10px; background: #fafbfe; }
.target-box span { display: block; color: #8a8ea4; font-size: 10px; line-height: 1.5; }
.target-box strong { display: block; margin-top: 2px; color: #30324c; font-size: 13px; font-weight: 600; overflow-wrap: anywhere; }
.target-box p { margin: 3px 0 0; color: #767a93; font-size: 10.5px; line-height: 1.6; }
</style>
