// Vitest setup: the template global __() that installI18n() provides at runtime.
import { config } from '@vue/test-utils'
import { __ } from '@/i18n'

config.global.mocks = { __ }

// jsdom has no layout: stub what reka-ui calls.
if (typeof Element !== 'undefined') {
  Element.prototype.scrollIntoView ??= function () {}
  globalThis.ResizeObserver ??= class {
    observe() {}
    unobserve() {}
    disconnect() {}
  } as unknown as typeof ResizeObserver
  // Every browser has CSS.escape; jsdom 29 (kept for Node 24.0 to 24.14, the Node a Frappe 16 bench may have) does not.
  // CSSOM's serialize-an-identifier, as https://drafts.csswg.org/cssom/#serialize-an-identifier gives it.
  const css = ((globalThis as { CSS?: Partial<typeof CSS> }).CSS ??= {}) as { escape?: (value: string) => string }
  css.escape ??= (value: string) => {
    const s = String(value)
    let out = ''
    for (let i = 0; i < s.length; i++) {
      const code = s.charCodeAt(i)
      if (code === 0) out += '�'
      else if ((code >= 0x1 && code <= 0x1f) || code === 0x7f || (i === 0 && code >= 0x30 && code <= 0x39) ||
        (i === 1 && code >= 0x30 && code <= 0x39 && s.charCodeAt(0) === 0x2d)) out += `\\${code.toString(16)} `
      else if (i === 0 && s.length === 1 && code === 0x2d) out += `\\${s[i]}`
      else if (code >= 0x80 || code === 0x2d || code === 0x5f || (code >= 0x30 && code <= 0x39) ||
        (code >= 0x41 && code <= 0x5a) || (code >= 0x61 && code <= 0x7a)) out += s[i]
      else out += `\\${s[i]}`
    }
    return out
  }
}
