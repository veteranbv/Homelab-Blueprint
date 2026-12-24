import { defineHastPlugin } from 'satteri'

/** On a small screen a wide table scrolls sideways. In Safari the keyboard can scroll it only if it takes the focus. */
export const focusableTables = defineHastPlugin({
  name: 'focusable-tables',
  element: {
    filter: ['table'],
    visit(node, ctx) {
      ctx.setProperty(node, 'tabIndex', 0)
    },
  },
})
