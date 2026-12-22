<script setup lang="ts">
import { computed } from 'vue'
import {
  BookOpen,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  FileSearch,
  LoaderCircle,
  PencilLine,
  RefreshCw,
} from 'lucide-vue-next'
import type { EvidenceSelection, ResumeDraft } from '@/types/resume'

const props = defineProps<{
  draft: ResumeDraft
  selected: EvidenceSelection | null
  currentPage: number
  currentText: string
  totalPages: number
  pageLoading: boolean
  pageError: string
  evidencePage: number | null
  isMock: boolean
  sourceUrl: string | null
  viewMode: 'text' | 'pdf'
}>()
const emit = defineEmits<{
  'change-page': [page: number]
  'retry-page': []
  'request-view': [mode: 'text' | 'pdf']
}>()

const pdfAvailable = computed(() => !props.isMock && Boolean(props.sourceUrl))

interface TextSegment { text: string; highlight: boolean }
const segments = computed<TextSegment[]>(() => {
  const text = props.currentText || ''
  if (!text) return []
  const evidence = props.selected?.evidence.trim() ?? ''
  if (
    !evidence ||
    props.selected?.status !== 'extracted' ||
    props.pageLoading ||
    props.evidencePage !== props.currentPage
  ) {
    return [{ text, highlight: false }]
  }
  const result: TextSegment[] = []
  let cursor = 0
  while (cursor < text.length) {
    const found = text.indexOf(evidence, cursor)
    if (found < 0) {
      result.push({ text: text.slice(cursor), highlight: false })
      break
    }
    if (found > cursor) result.push({ text: text.slice(cursor, found), highlight: false })
    result.push({ text: text.slice(found, found + evidence.length), highlight: true })
    cursor = found + evidence.length
  }
  return result.length ? result : [{ text, highlight: false }]
})

const evidenceUnlocated = computed(() =>
  Boolean(
    props.selected &&
      props.selected.status === 'extracted' &&
      props.selected.evidence.trim() &&
      props.evidencePage === null &&
      !props.pageLoading,
  ),
)
const pageTextEmpty = computed(() => !props.currentText.trim() && !props.pageLoading && !props.pageError)

function movePage(delta: number): void {
  const next = props.currentPage + delta
  if (next >= 1 && next <= props.totalPages) emit('change-page', next)
}
</script>

<template>
  <aside class="evidence-panel surface-card" aria-label="PDF 原文与证据">
    <header class="evidence-head">
      <div>
        <div class="evidence-eyebrow">原文与证据</div>
        <h2>PDF 原文预览</h2>
      </div>
      <div v-if="!isMock" class="view-switch" role="group" aria-label="原文视图">
        <button type="button" :class="{ 'is-active': viewMode === 'text' }" @click="emit('request-view', 'text')">解析原文</button>
        <button v-if="pdfAvailable" type="button" :class="{ 'is-active': viewMode === 'pdf' }" @click="emit('request-view', 'pdf')">PDF 原件</button>
      </div>
    </header>

    <div v-if="!selected" class="evidence-banner is-empty">
      <div class="banner-title"><FileSearch :size="14" />当前字段证据</div>
      <p>点击左侧任意字段、技能或项目，这里会联动展示它的原文依据与来源。</p>
    </div>
    <div v-else-if="selected.status === 'extracted'" class="evidence-banner has-evidence">
      <div class="banner-title">
        <span><FileSearch :size="14" />{{ selected.label }} · 原文证据</span>
        <span v-if="evidencePage" class="page-locator">第 {{ evidencePage }} 页</span>
      </div>
      <blockquote>{{ selected.evidence }}</blockquote>
      <p v-if="evidenceUnlocated" class="locate-note">未能在单页原文中精确匹配此证据（可能跨页或含换行差异），因此只展示真实证据文本，不伪造高亮。</p>
    </div>
    <div v-else-if="selected.status === 'user'" class="evidence-banner is-manual">
      <div class="banner-title"><PencilLine :size="14" />{{ selected.label }} · 用户补充 / 手动修改</div>
      <p>该内容没有原文证据，不是 AI 从 PDF 提取的结果。确认仅代表你本人认可，不代表系统独立验证了学历、经历等外部事实。</p>
    </div>
    <div v-else class="evidence-banner is-empty">
      <div class="banner-title"><FileSearch :size="14" />{{ selected.label }} · 未填写</div>
      <p>当前字段为空、没有原文证据；缺失信息保持未知，不会自动编造。</p>
    </div>

    <div class="evidence-preview-area">
      <template v-if="viewMode === 'text' || !pdfAvailable">
        <div class="preview-toolbar">
          <span class="preview-label"><BookOpen :size="13" />解析原文</span>
          <div class="page-nav" role="group" aria-label="原文页码">
            <button type="button" aria-label="上一页" :disabled="currentPage <= 1" @click="movePage(-1)"><ChevronLeft :size="15" /></button>
            <span>{{ currentPage }} / {{ Math.max(totalPages, 1) }}</span>
            <button type="button" aria-label="下一页" :disabled="currentPage >= totalPages" @click="movePage(1)"><ChevronRight :size="15" /></button>
          </div>
        </div>
        <div class="source-preview" :aria-busy="pageLoading">
          <div v-if="pageLoading" class="preview-state"><LoaderCircle :size="18" class="spin" />正在读取原文…</div>
          <div v-else-if="pageError" class="preview-state is-error"><span>{{ pageError }}</span><button type="button" class="retry-button" @click="emit('retry-page')"><RefreshCw :size="12" />重试</button></div>
          <div v-else-if="pageTextEmpty" class="preview-state">本页未提取到文本，可能为空白页或图片型页面；本工具不提供 OCR，也不伪造内容。</div>
          <div v-else class="page-text"><template v-for="(segment, index) in segments" :key="index"><mark v-if="segment.highlight">{{ segment.text }}</mark><span v-else>{{ segment.text }}</span></template></div>
        </div>
      </template>

      <template v-else>
        <div class="pdf-toolbar">
          <a :href="sourceUrl ?? undefined" target="_blank" rel="noopener noreferrer">在新窗口打开 PDF <ExternalLink :size="12" /></a>
        </div>
        <iframe class="pdf-frame" :src="sourceUrl ?? undefined" title="当前简历 PDF 原件预览"></iframe>
      </template>
    </div>

    <footer class="evidence-foot">
      <p v-if="isMock">演示模式仅提供合成原文文本，不生成或解析真实 PDF 文件。</p>
      <p v-else>原文按真实页序展示；解析器不提供可靠坐标，因此不使用伪造的 PDF 高亮位置。</p>
    </footer>
  </aside>
</template>

<style scoped>
.evidence-panel { display: flex; flex-direction: column; min-width: 0; padding: 16px 16px 14px; }
.evidence-head { display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 8px; }
.evidence-eyebrow { color: #6a6e85; font-size: 10.5px; font-weight: 500; }
.evidence-head h2 { margin: 5px 0 0; color: #242438; font-size: 15px; font-weight: 600; letter-spacing: -0.01em; }
.view-switch { display: inline-flex; gap: 2px; padding: 3px; border: 1px solid #e8eaf4; border-radius: 8px; background: #f8f9fd; }
.view-switch button { border: 0; border-radius: 6px; background: transparent; color: #7c8097; font-size: 10.5px; line-height: 1.4; padding: 4px 8px; outline: none; }
.view-switch button.is-active { background: #ffffff; color: #5156c9; font-weight: 600; box-shadow: 0 1px 2px rgba(36, 36, 56, 0.08); }
.view-switch button:focus-visible { box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.28); }
.evidence-banner { display: grid; gap: 6px; margin-top: 12px; padding: 10px 11px; border: 1px solid #e7e9f2; border-radius: 9px; background: #fafbfe; color: #63677f; }
.evidence-banner.has-evidence { border-color: #ecd9aa; background: #fff9e9; color: #6d562e; }
.evidence-banner.is-manual { border-color: #d5d9fa; background: #f4f5ff; color: #565a82; }
.evidence-banner.is-empty { border-style: dashed; }
.banner-title { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 6px; font-size: 11px; font-weight: 600; }
.banner-title > span:first-child, .banner-title:not(:has(span)) { display: inline-flex; align-items: center; gap: 5px; }
.evidence-banner > .banner-title { justify-content: flex-start; }
.banner-title:has(.page-locator) { justify-content: space-between; }
.banner-title:has(.page-locator) > span:first-child { display: inline-flex; align-items: center; gap: 5px; }
.page-locator { border-radius: 5px; background: #f5e6c1; color: #805f23; font-size: 9.5px; padding: 2px 6px; }
.evidence-banner blockquote { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; color: #4e3b1c; font-family: inherit; font-size: 12px; line-height: 1.75; }
.evidence-banner p { margin: 0; font-size: 11px; line-height: 1.65; }
.locate-note { color: #956b2d; font-size: 10px !important; }
.evidence-preview-area { display: flex; min-height: 0; flex-direction: column; }
.preview-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-top: 14px; padding-bottom: 7px; }
.preview-label { display: inline-flex; align-items: center; gap: 5px; color: #4b4e66; font-size: 11.5px; font-weight: 600; }
.page-nav { display: inline-flex; align-items: center; gap: 6px; color: #74788f; font-size: 10.5px; }
.page-nav button { display: inline-flex; width: 26px; height: 26px; align-items: center; justify-content: center; border: 1px solid #e1e4ef; border-radius: 7px; background: #ffffff; color: #666b84; outline: none; }
.page-nav button:hover:not(:disabled) { border-color: #bcc3ef; color: #5156c9; }
.page-nav button:disabled { opacity: 0.38; }
.page-nav button:focus-visible { box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.28); }
.source-preview { min-height: 270px; max-height: 540px; overflow: auto; padding: 15px 14px; border: 1px solid #e5e7f0; border-radius: 10px; background: #f9fafe; }
.preview-state { display: flex; min-height: 230px; flex-direction: column; align-items: center; justify-content: center; gap: 9px; color: #85899f; font-size: 11.5px; line-height: 1.65; padding: 16px; text-align: center; }
.preview-state.is-error { color: #b34d4d; }
.retry-button { display: inline-flex; align-items: center; gap: 4px; border: 1px solid #e3c2c2; border-radius: 7px; background: #ffffff; color: #a24545; font-size: 11px; padding: 4px 9px; }
.page-text { margin: 0; color: #4f5268; font-family: inherit; font-size: 12px; line-height: 1.9; white-space: pre-wrap; word-break: break-word; }
.page-text mark { border-radius: 3px; background: #ffedb3; color: #3e2f16; padding: 1px 2px; box-decoration-break: clone; -webkit-box-decoration-break: clone; }
.pdf-toolbar { display: flex; justify-content: flex-end; margin-top: 14px; padding-bottom: 7px; }
.pdf-toolbar a { display: inline-flex; align-items: center; gap: 4px; color: #565acc; font-size: 10.5px; text-decoration: none; }
.pdf-toolbar a:hover { text-decoration: underline; }
.pdf-frame { width: 100%; height: 500px; border: 1px solid #e5e7f0; border-radius: 10px; background: #f5f6fb; }
.evidence-foot { margin-top: 12px; padding-top: 10px; border-top: 1px solid #eff0f6; }
.evidence-foot p { margin: 0; color: #8a8ea4; font-size: 10px; line-height: 1.65; }
.spin { animation: resume-spin 850ms linear infinite; }
@keyframes resume-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .spin { animation: none; } }
@media (min-width: 960px) {
  .evidence-panel { height: 100%; min-height: 0; overflow: hidden; }
  .evidence-head, .evidence-banner, .evidence-foot { flex: 0 0 auto; }
  .evidence-banner blockquote { max-height: 112px; overflow-y: auto; }
  .evidence-preview-area { flex: 1 1 auto; overflow: hidden; }
  .preview-toolbar, .pdf-toolbar { flex: 0 0 auto; }
  .source-preview { flex: 1 1 auto; min-height: 0; max-height: none; overflow-y: auto; overscroll-behavior: contain; }
  .pdf-frame { flex: 1 1 auto; min-height: 0; height: auto; }
}
@media (max-width: 959px) {
  .evidence-panel { padding: 14px; }
  .source-preview { max-height: 430px; }
}
</style>
