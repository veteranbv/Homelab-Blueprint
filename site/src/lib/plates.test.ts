import { readdirSync } from 'node:fs'
import { describe, expect, it } from 'vitest'
import { PLATES } from '../plates/models'
import { plateForChapter } from './plates'

function chapterId(source: string): string {
  return source.slice('docs/'.length, -'.md'.length)
}

describe('plate for a chapter', () => {
  it('follows the chapter list on each plate', () => {
    const listed = new Set(PLATES.flatMap((plate) => plate.chapters.map(chapterId)))
    const files = readdirSync('docs').filter((name) => /^\d{2}-.+\.md$/.test(name))
    expect(files.length).toBeGreaterThan(0)
    for (const file of files) {
      const id = file.slice(0, -'.md'.length)
      const plate = plateForChapter(id)
      if (listed.has(id)) {
        expect(plate?.chapters, id).toContain(`docs/${id}.md`)
      } else {
        expect(plate, id).toBeUndefined()
      }
    }
  })
})
