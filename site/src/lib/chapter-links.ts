import { defineHastPlugin } from 'satteri'

const CHAPTER_FILE = /^(?:\.\.\/|\.\/)?(\d{2}-[a-z0-9-]+)\.md(#[^#]*)?$/
const README_FILE = /^(?:\.\.\/|\.\/)?README\.md(#[^#]*)?$/
const RELATIVE_IMAGE = /^(?:\.\.\/|\.\/)?images\/(\S+?)(#[^#]*)?$/

function sitePrefix(base: string): string {
  if (base === '/' || base === '') return ''
  return base.replace(/\/$/, '')
}

export function rewriteChapterReference(value: string, base: string): string {
  if (/^[a-z][a-z0-9+.-]*:/i.test(value) || value.startsWith('//') || value.startsWith('/') || value.startsWith('#')) {
    return value
  }
  const prefix = sitePrefix(base)
  const chapter = CHAPTER_FILE.exec(value)
  if (chapter) return `${prefix}/chapters/${chapter[1]}/${chapter[2] ?? ''}`
  const readme = README_FILE.exec(value)
  if (readme) return `${prefix}/${readme[1] ?? ''}`
  const image = RELATIVE_IMAGE.exec(value)
  if (image) return `${prefix}/images/${image[1]}${image[2] ?? ''}`
  return value
}

export function rewriteSrcset(value: string, base: string): string {
  return value
    .split(',')
    .map((candidate) => {
      const trimmed = candidate.trim()
      if (!trimmed) return trimmed
      const [url, ...descriptor] = trimmed.split(/\s+/)
      return [rewriteChapterReference(url, base), ...descriptor].join(' ')
    })
    .join(', ')
}

export function rewriteRawHtml(html: string, base: string): string {
  return html.replace(
    /\b(src|href|srcset)\s*=\s*(["'])(.*?)\2/gi,
    (match, attr: string, quote: string, value: string) => {
      const rewritten = attr.toLowerCase() === 'srcset' ? rewriteSrcset(value, base) : rewriteChapterReference(value, base)
      return rewritten === value ? match : `${attr}=${quote}${rewritten}${quote}`
    },
  )
}

export function createChapterLinkPlugin(base: string) {
  return defineHastPlugin({
    name: 'chapter-links',
    element: {
      filter: ['a', 'img'],
      visit(node, ctx) {
        for (const key of ['href', 'src'] as const) {
          const value = node.properties[key]
          if (typeof value !== 'string') continue
          const rewritten = rewriteChapterReference(value, base)
          if (rewritten !== value) ctx.setProperty(node, key, rewritten)
        }
        const srcset = node.properties.srcSet
        if (typeof srcset === 'string') {
          const rewritten = rewriteSrcset(srcset, base)
          if (rewritten !== srcset) ctx.setProperty(node, 'srcSet', rewritten)
        }
      },
    },
    raw(node, ctx) {
      const rewritten = rewriteRawHtml(node.value, base)
      if (rewritten !== node.value) ctx.setField(node, 'value', rewritten)
    },
  })
}
