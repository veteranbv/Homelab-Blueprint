import { readFileSync } from 'node:fs'
import { markdownToHtml } from 'satteri'
import { describe, expect, it } from 'vitest'
import { createChapterLinkPlugin, rewriteChapterReference, rewriteRawHtml, rewriteSrcset } from './chapter-links'

describe('chapter references published from the guide', () => {
  it('turns the networking chapter image and next link into site routes', () => {
    const markdown = readFileSync('docs/04-networking.md', 'utf8')
    const image = markdown.match(/src="([^"]+)"/)?.[1]
    const next = markdown.match(/\]\(([^)]+\.md)\)/)?.[1]
    expect(image).toBe('images/plate-03.png')
    expect(next).toBe('05-storage-backup.md')
    expect(rewriteChapterReference(image ?? '', '/')).toBe('/images/plate-03.png')
    expect(rewriteChapterReference(next ?? '', '/')).toBe('/chapters/05-storage-backup/')
    expect(rewriteChapterReference(image ?? '', '/guide')).toBe('/guide/images/plate-03.png')
    expect(rewriteChapterReference(next ?? '', '/guide')).toBe('/guide/chapters/05-storage-backup/')
  })

  it('sends the closing chapter back to the guide', () => {
    const markdown = readFileSync('docs/11-grow-share.md', 'utf8')
    const href = markdown.match(/\]\(([^)]*README\.md[^)]*)\)/)?.[1]
    expect(href).toBe('../README.md')
    expect(rewriteChapterReference(href ?? '', '/')).toBe('/')
    expect(rewriteChapterReference(href ?? '', '/Homelab-Blueprint')).toBe('/Homelab-Blueprint/')
  })

  it('leaves citations and already-routed URLs alone', () => {
    expect(rewriteChapterReference('https://docs.pi-hole.net/', '/guide')).toBe('https://docs.pi-hole.net/')
    expect(rewriteChapterReference('/chapters/04-networking/', '/')).toBe('/chapters/04-networking/')
    expect(rewriteChapterReference('#dns-and-dhcp', '/')).toBe('#dns-and-dhcp')
  })

  it('rewrites every srcset candidate', () => {
    expect(rewriteSrcset('images/plate-03.png 1x, images/plate-03-2x.png 2x', '/')).toBe(
      '/images/plate-03.png 1x, /images/plate-03-2x.png 2x',
    )
  })

  it('rewrites the raw plate image and the markdown next link together', () => {
    const markdown = readFileSync('docs/04-networking.md', 'utf8')
    const { html } = markdownToHtml(markdown, { hastPlugins: [createChapterLinkPlugin('/')] })
    expect(html).toContain('src="/images/plate-03.png"')
    expect(html).not.toContain('src="images/plate-03.png"')
    expect(html).toContain('href="/chapters/05-storage-backup/"')
    expect(html).not.toContain('href="05-storage-backup.md"')
    expect(html).toContain('href="https://docs.pi-hole.net/"')
    expect(rewriteRawHtml('<img src="images/plate-04.png">', '/guide')).toBe('<img src="/guide/images/plate-04.png">')
  })
})
