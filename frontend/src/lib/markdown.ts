import DOMPurify from 'dompurify'
import { marked } from 'marked'

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

marked.use({
  gfm: true,
  breaks: true,
  renderer: {
    // Assistant output never loads remote or inline images: the markdown is
    // rendered as text only, so no request leaves the page.
    image({ href, text }) {
      const alt = escapeHtml((text || '').trim() || '未命名图片')
      const source = escapeHtml((href || '').trim())
      return `<span class="md-image-placeholder">图片未加载：${alt}${source ? `（${source}）` : ''}</span>`
    },
  },
})

/**
 * Renders Markdown for assistant replies. Raw HTML is not trusted: every
 * generated fragment is passed through DOMPurify before entering v-html.
 */
export function renderSafeMarkdown(source: string): string {
  const raw = marked.parse(source, { async: false, gfm: true, breaks: true }) as string
  return DOMPurify.sanitize(raw, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ['style', 'form', 'input', 'button', 'textarea', 'select', 'option', 'iframe', 'object', 'embed', 'svg', 'math', 'link', 'meta', 'img', 'picture', 'source', 'video', 'audio', 'track'],
    FORBID_ATTR: ['style', 'src', 'srcset', 'onerror', 'onclick', 'onload'],
  })
}
