import { readdirSync } from 'node:fs'
import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

const PLATES = [
  ['plate-01', '01-question-sheet'],
  ['plate-02', '02-one-useful-host'],
  ['plate-03', '03-trust-boundaries'],
  ['plate-04', '04-recovery-chain'],
  ['plate-05', '05-bounded-automation'],
] as const

function collectPageErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  return errors
}

// Input sent before the page is interactive is lost, so wait for every component.
async function openInteractive(page: Page, path: string): Promise<void> {
  await page.goto(path)
  await expect(page.locator('astro-island[ssr]')).toHaveCount(0)
}

async function bodyOverflowX(page: Page): Promise<number> {
  return page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  )
}

// Lists each label of a drawing that a line crosses, or that a shape or another label covers.
function unreadableLabels(svg: Element): string[] {
  const parts = [...svg.querySelectorAll('.title-block *, .plate-body *')]
  const shapes = parts
    .filter((part) => part instanceof SVGGeometryElement)
    .map((element) => {
      const { fill, stroke } = getComputedStyle(element)
      const { left, right, top, bottom } = element.getBoundingClientRect()
      return {
        element,
        filled: fill !== 'none',
        lined: stroke !== 'none',
        stamp: element.closest('.failure-stamp'),
        near: ({ x, y }: DOMPoint) => x > left - 4 && x < right + 4 && y > top - 4 && y < bottom + 4,
        inverse: element.getScreenCTM()!.inverse(),
      }
    })
  const labels = parts
    .filter((part) => part instanceof SVGTextElement)
    .map((element) => {
      const style = getComputedStyle(element)
      const matrix = element.getScreenCTM()!
      const start = element.getStartPositionOfChar(0)
      const end = element.getEndPositionOfChar(element.getNumberOfChars() - 1).x
      return {
        element,
        left: start.x,
        right: end - (Number.parseFloat(style.letterSpacing) || 0),
        top: start.y - Number.parseFloat(style.fontSize) * 0.7,
        bottom: start.y,
        matrix,
        inverse: matrix.inverse(),
      }
    })
  const problems = new Set<string>()
  for (const label of labels) {
    const name = label.element.textContent
    const stamp = label.element.closest('.failure-stamp')
    const points: DOMPoint[] = []
    for (let x = label.left; x <= label.right; x += 2) {
      for (const part of [0.1, 0.5, 0.9]) {
        const y = label.top + (label.bottom - label.top) * part
        points.push(new DOMPoint(x, y).matrixTransform(label.matrix))
      }
    }
    const isLater = (other: Element) =>
      Boolean(label.element.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING)
    // Paint the shapes in order. A line counts only where no later shape hides it again.
    const crossed = points.map(() => false)
    for (const { element, filled, lined, stamp: shapeStamp, near, inverse } of shapes) {
      // A failure crosses out the card it hits, but must not cross out the words that name it.
      const crosses = lined && (!shapeStamp || shapeStamp === stamp)
      points.forEach((point, index) => {
        if (!near(point)) return
        const local = point.matrixTransform(inverse)
        if (filled && element.isPointInFill(local)) {
          crossed[index] = false
          if (isLater(element)) problems.add(`a shape covers "${name}"`)
        }
        if (crosses && element.isPointInStroke(local)) crossed[index] = true
      })
    }
    if (crossed.includes(true)) problems.add(`a line crosses "${name}"`)
    for (const other of labels.filter((candidate) => isLater(candidate.element))) {
      const overlap = points.some((point) => {
        const { x, y } = point.matrixTransform(other.inverse)
        return x > other.left && x < other.right && y > other.top && y < other.bottom
      })
      if (overlap) problems.add(`"${other.element.textContent}" covers "${name}"`)
    }
  }
  return [...problems]
}

test('landing renders the unified guide without console errors', async ({ page }) => {
  const errors = collectPageErrors(page)
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'A working manual for a useful homelab.' })).toBeVisible()
  await expect(page.getByRole('link', { name: './guide' })).toHaveClass(/is-active/)
  expect(errors).toEqual([])
})

test('unknown routes return a useful 404', async ({ page }) => {
  const response = await page.goto('/route-that-does-not-exist/')
  expect(response?.status()).toBe(404)
  await expect(page.getByRole('heading', { name: 'That page is not in the blueprint.' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'return to the guide' })).toBeVisible()
})

test('every chapter is static, canonical, and linked to its neighbors', async ({ page }) => {
  await page.goto('/chapters/04-networking/')
  await expect(page.getByRole('heading', { name: 'Design networking and access' })).toBeVisible()
  await expect(page.locator('link[rel="canonical"]')).toHaveAttribute(
    'href',
    'https://homelab.codes/guide/chapters/04-networking/',
  )
  await expect(page.getByRole('link', { name: 'Protect storage and prove recovery', exact: true })).toBeVisible()
  await expect(page.getByRole('img', { name: /top-down plan of three rooms/i })).toBeVisible()
})

test('the link under a chapter drawing opens that drawing', async ({ page }) => {
  await page.goto('/chapters/05-storage-backup/')
  await page.getByRole('link', { name: 'Open the interactive drawing.' }).click()
  await expect(page).toHaveURL(/\/plates\/04-recovery-chain\/$/)
})

test('chapter prose uses site routes for images and the next chapter', async ({ page }) => {
  await page.goto('/chapters/04-networking/')
  const prose = page.locator('.chapter-prose')
  await expect(prose.locator('img')).toHaveAttribute('src', '/images/plate-03.png')
  expect((await page.request.get('/images/plate-03.png')).ok()).toBe(true)
  await expect(prose.getByRole('link', { name: 'Protect storage and prove recovery' })).toHaveAttribute(
    'href',
    '/chapters/05-storage-backup/',
  )

  await page.goto('/chapters/11-grow-share/')
  await expect(page.locator('.chapter-prose').getByRole('link', { name: 'Homelab Blueprint' })).toHaveAttribute(
    'href',
    '/',
  )
})

test('builder produces a permalink and copies a Markdown plan', async ({ page, context }) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])
  await openInteractive(page, '/builder/')
  await page.getByRole('radio', { name: /Make the invisible visible/ }).check()
  await page.getByRole('radio', { name: /Mixed VMs/ }).check()
  await page.getByRole('radio', { name: /No\. Recovery/ }).check()
  await expect(page.getByRole('heading', { name: 'Proxmox VE + small Linux guests' })).toBeVisible()
  await expect(page.locator('.recommendation dd')).toHaveText([
    'Make the invisible visible',
    'An existing computer, one Linux install, and one service you care about.',
    'Add Compose, monitoring, and virtualization only when the lesson needs them.',
  ])
  await expect(page).toHaveURL(/workload=mixed/)
  await expect(page).toHaveURL(/data=valuable/)
  await page.getByRole('button', { name: 'Copy as Markdown' }).click()
  await expect(page.getByRole('button', { name: 'Copied as Markdown' })).toBeVisible()
  expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(`## Proxmox VE + small Linux guests

Do not buy another machine until the current one has a measured limit.

- Outcome: Make the invisible visible
- Start with: An existing computer, one Linux install, and one service you care about.
- Next: Add Compose, monitoring, and virtualization only when the lesson needs them.

1. Define one useful workload and its owner.
2. Build the smallest foundation: Proxmox VE + small Linux guests.
3. Create an encrypted copy on another failure domain, then restore it.
4. Add reachability, host health, job heartbeats, and an alert path.
5. Run it for a month before adding another layer.

Blueprint: ${page.url()}`)
})

for (const [query, outcome, workload, data] of [
  ['?goal=learn', /Make the invisible visible/, /Containers on one host/, /No\. Recovery/],
  ['?goal=infrastructure&workload=one-host&data=valuable', /Practice serious operations/, /Containers on one host/, /No\. Recovery/],
  ['?goal=ai&workload=cluster&data=disposable', /Give an agent guardrails/, /multi-node or Kubernetes/, /Yes\. Document/],
] as const) {
  test(`shared builder link ${query} opens on its own choices`, async ({ page }) => {
    const errors = collectPageErrors(page)
    await page.goto(`/builder/${query}`)
    await expect(page.getByRole('radio', { name: outcome })).toBeChecked()
    await expect(page.locator('.outcome-options label.is-selected')).toHaveText(outcome)
    await expect(page.getByRole('radio', { name: workload })).toBeChecked()
    await expect(page.getByRole('radio', { name: data })).toBeChecked()
    expect(errors).toEqual([])
  })
}

test('builder says when the browser refuses to copy', async ({ page }) => {
  const errors = collectPageErrors(page)
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText: () => Promise.reject(new Error('denied')) },
    })
  })
  await openInteractive(page, '/builder/')
  await page.getByRole('button', { name: 'Copy as Markdown' }).click()
  await expect(page.getByRole('button', { name: 'Could not copy. Try again.' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Copy as Markdown' })).toBeVisible()
  expect(errors).toEqual([])
})

test.describe('interactive plates', () => {
  test('a link with a plate hash opens that plate', async ({ page }) => {
    const errors = collectPageErrors(page)
    await page.goto('/plates/01-question-sheet/#plate-03')
    await expect(page.locator('#tab-plate-03')).toHaveAttribute('aria-selected', 'true')
    await expect(page.getByTestId('plate-canvas-plate-03')).toBeAttached()
    await expect(page).toHaveTitle(/^Plate 03: /)
    expect(errors).toEqual([])
  })

  test('all five direct routes hydrate the matching plate', async ({ page }) => {
    for (const [id, slug] of PLATES) {
      await page.goto(`/plates/${slug}/`)
      await expect(page.locator(`#tab-${id}`)).toHaveAttribute('aria-selected', 'true')
      await expect(page.locator(`[data-plate="${id}"]`).first()).toHaveAttribute('data-theme', 'dark')
    }
  })

  test('failure selection changes plate state', async ({ page }) => {
    await openInteractive(page, '/plates/02-one-useful-host/')
    await page.getByLabel(/simulate a failure/i).selectOption('host')
    await expect(
      page.getByTestId('plate-canvas-plate-02').locator('[data-plate="plate-02"]'),
    ).toHaveAttribute('data-failure', 'host')
    await expect(page.locator('.plate-failure-lesson')).toContainText(/lives outside this host/i)
  })

  test('stamps stay on the card they mark', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name === 'mobile-380', 'the small screen hides the drawing')
    for (const reducedMotion of ['no-preference', 'reduce'] as const) {
      await page.emulateMedia({ reducedMotion })
      for (const [slug, failure, count] of [
        ['04-recovery-chain', 'none', 1],
        ['05-bounded-automation', 'identity', 4],
      ] as const) {
        await openInteractive(page, `/plates/${slug}/`)
        await page.getByLabel(/simulate a failure/i).selectOption(failure)
        const drawing = page.locator('.plate-canvas svg')
        await expect(drawing.locator('.failure-stamp')).toHaveCount(count)
        const outside = await drawing.evaluate(async (svg) => {
          const running = svg.getAnimations({ subtree: true })
          await Promise.all(running.filter((a) => a.effect?.getTiming().iterations === 1).map((a) => a.finished))
          return [...svg.querySelectorAll('.failure-stamp')].filter((stamp) => {
            // The first shape in the group around a stamp is its card. One stamp hangs a little over.
            const card = stamp.closest('g:has(> :is(rect, path)):not(.failure-stamp)')!.querySelector(':scope > :is(rect, path)')!
            const [inner, outer] = [stamp.getBoundingClientRect(), card.getBoundingClientRect()]
            return inner.left < outer.left || inner.right > outer.right || inner.top < outer.top || inner.bottom > outer.bottom + 8
          }).map((stamp) => stamp.textContent)
        })
        expect.soft(outside, `${slug}, motion ${reducedMotion}`).toEqual([])
      }
    }
  })

  test('every label on a drawing can be read', async ({ page }, testInfo) => {
    test.skip(testInfo.project.name === 'mobile-380', 'the small screen hides the drawing')
    await page.emulateMedia({ reducedMotion: 'reduce' })
    for (const [id, slug] of PLATES) {
      await openInteractive(page, `/plates/${slug}/`)
      const failures = page.getByLabel(/simulate a failure/i)
      const drawing = page.locator('.plate-canvas svg')
      for (const failure of await failures.locator('option').evaluateAll((all) => all.map((one) => one.getAttribute('value')!))) {
        await failures.selectOption(failure)
        await expect(drawing).toHaveAttribute('data-failure', failure)
        expect.soft(await drawing.evaluate(unreadableLabels), `${id}, failure ${failure}`).toEqual([])
      }
    }
  })

  test('keys move the selection, the focus, the title and the shareable URL', async ({ page }) => {
    await openInteractive(page, '/plates/01-question-sheet/')
    await page.locator('#tab-plate-01').focus()
    for (const [key, number] of [
      ['ArrowRight', 2],
      ['ArrowLeft', 1],
      ['ArrowLeft', 5],
      ['ArrowRight', 1],
      ['End', 5],
      ['Home', 1],
    ] as const) {
      const [id, slug] = PLATES[number - 1]
      await page.keyboard.press(key)
      await expect(page.locator(`#tab-${id}`)).toHaveAttribute('aria-selected', 'true')
      await expect(page.locator(`#tab-${id}`)).toBeFocused()
      await expect(page).toHaveTitle(new RegExp(`^Plate 0${number}: `))
      await expect(page).toHaveURL(new RegExp(`/plates/${slug}/$`))
    }
  })

  test('reduced motion keeps the selected plate usable', async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' })
    await page.goto('/plates/04-recovery-chain/')
    await expect(page.locator('.fade-in').first()).toHaveCSS('animation-name', 'none')
    await expect(page.locator('.fade-in').first()).toHaveCSS('opacity', '1')
    await expect(page.getByTestId('plate-canvas-plate-04')).toHaveClass(/is-static/)
    expect(await bodyOverflowX(page)).toBeLessThanOrEqual(1)
  })
})

test('mobile reader replaces the unreadably small SVG', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'mobile-380', 'mobile project only')
  await page.goto('/plates/02-one-useful-host/')
  await expect(page.getByTestId('plate-reader-plate-02')).toBeVisible()
  await expect(page.getByTestId('plate-canvas-plate-02')).toBeHidden()
  expect(await bodyOverflowX(page)).toBeLessThanOrEqual(1)
})

test('the keyboard can open, scroll and close the full drawing', async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== 'mobile-380', 'mobile project only')
  await openInteractive(page, '/plates/02-one-useful-host/')
  await page.getByRole('button', { name: 'Inspect the full drawing' }).focus()
  await page.keyboard.press('Enter')
  const viewer = page.getByRole('dialog', { name: 'One useful host' })
  await expect(viewer).toBeVisible()
  const { violations } = await new AxeBuilder({ page }).analyze()
  expect(violations.map((item) => item.id)).toEqual([])
  const drawing = viewer.getByRole('region', { name: 'Full drawing' })
  await page.keyboard.press('Tab')
  await expect(drawing).toBeFocused()
  await page.keyboard.press('ArrowRight')
  await expect.poll(() => drawing.evaluate((element) => element.scrollLeft)).toBeGreaterThan(0)
  await page.keyboard.press('Escape')
  await expect(viewer).toBeHidden()
})

const chapters = readdirSync('docs').filter((name) => /^\d{2}-.+\.md$/.test(name))
for (const route of [
  '/',
  '/builder/',
  '/plates/',
  ...PLATES.map(([, slug]) => `/plates/${slug}/`),
  ...chapters.map((name) => `/chapters/${name.replace(/\.md$/, '')}/`),
]) {
  test(`no accessibility findings on ${route}`, async ({ page }) => {
    await page.goto(route)
    const { violations } = await new AxeBuilder({ page }).analyze()
    expect(violations.map((item) => `${item.id}: ${item.nodes.map((node) => node.target).join(' ')}`)).toEqual([])
  })
}
