<script setup lang="ts">
import { computed } from 'vue'
import { renderSafeMarkdown } from '@/lib/markdown'

const props = defineProps<{
  content: string
}>()

const html = computed(() => renderSafeMarkdown(props.content))
</script>

<template>
  <div class="markdown-body" v-html="html" />
</template>

<style scoped>
.markdown-body {
  overflow-wrap: anywhere;
  color: #34364e;
  font-size: 13.5px;
  line-height: 1.75;
}

.markdown-body :deep(> :first-child) {
  margin-top: 0;
}

.markdown-body :deep(> :last-child) {
  margin-bottom: 0;
}

.markdown-body :deep(p) {
  margin: 0 0 10px;
}

.markdown-body :deep(h1),
.markdown-body :deep(h2),
.markdown-body :deep(h3) {
  margin: 16px 0 8px;
  color: #242438;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.015em;
}

.markdown-body :deep(h1) {
  font-size: 19px;
}

.markdown-body :deep(h2) {
  font-size: 16px;
}

.markdown-body :deep(h3) {
  font-size: 14.5px;
}

.markdown-body :deep(ul),
.markdown-body :deep(ol) {
  margin: 6px 0 11px;
  padding-left: 21px;
}

.markdown-body :deep(ul) {
  list-style: disc;
}

.markdown-body :deep(ol) {
  list-style: decimal;
}

.markdown-body :deep(ul ul) {
  list-style: circle;
}

.markdown-body :deep(li) {
  margin: 3px 0;
}

.markdown-body :deep(li::marker) {
  color: #8085a3;
}

.markdown-body :deep(strong) {
  color: #242438;
  font-weight: 600;
}

.markdown-body :deep(a) {
  color: #4f54c8;
  text-decoration: underline;
  text-decoration-thickness: 1px;
  text-underline-offset: 2px;
}

.markdown-body :deep(code) {
  padding: 1px 5px;
  border-radius: 4px;
  background: #f1f3f9;
  color: #454a70;
  font-family: ui-monospace, 'Cascadia Code', Consolas, monospace;
  font-size: 12px;
}

.markdown-body :deep(pre) {
  margin: 10px 0 12px;
  padding: 12px 14px;
  overflow-x: auto;
  border: 1px solid #e6e8f1;
  border-radius: 10px;
  background: #f8f9fc;
  line-height: 1.65;
}

.markdown-body :deep(pre code) {
  padding: 0;
  background: transparent;
  color: #3c405c;
  font-size: 12px;
}

.markdown-body :deep(table) {
  display: block;
  width: max-content;
  max-width: 100%;
  margin: 10px 0 12px;
  overflow-x: auto;
  border-collapse: collapse;
  font-size: 12.5px;
  line-height: 1.55;
}

.markdown-body :deep(th),
.markdown-body :deep(td) {
  padding: 7px 11px;
  border: 1px solid #e1e4ef;
  text-align: left;
  vertical-align: top;
  white-space: nowrap;
}

.markdown-body :deep(th) {
  background: #f5f6fb;
  color: #3e405b;
  font-weight: 600;
}

.markdown-body :deep(blockquote) {
  margin: 10px 0 12px;
  padding: 2px 0 2px 12px;
  border-left: 2px solid #bdc3f6;
  color: #646882;
}

.markdown-body :deep(hr) {
  height: 1px;
  margin: 14px 0;
  border: 0;
  background: #e9ebf3;
}
</style>
