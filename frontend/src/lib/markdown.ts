import DOMPurify from 'dompurify'
import { marked } from 'marked'

marked.use({
  gfm: true,
  breaks: true,
})

/**
 * Renders Markdown for assistant replies. Raw HTML is not trusted: every
 * generated fragment is passed through DOMPurify before entering v-html.
 */
export function renderSafeMarkdown(source: string): string {
  const raw = marked.parse(source, { async: false, gfm: true, breaks: true }) as string
  return DOMPurify.sanitize(raw, {
    USE_PROFILES: { html: true },
    FORBID_TAGS: ['style', 'form', 'input', 'button', 'textarea', 'select', 'option', 'iframe', 'object', 'embed', 'svg', 'math', 'link', 'meta'],
    FORBID_ATTR: ['style', 'onerror', 'onclick', 'onload'],
  })
}
