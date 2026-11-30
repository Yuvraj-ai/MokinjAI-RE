import { describe, expect, it } from 'vitest'
import html from '../index.html?raw'

function directives(): Map<string, string> {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  const meta = doc.querySelector('meta[http-equiv="Content-Security-Policy"]')
  const content = meta?.getAttribute('content') ?? ''
  const map = new Map<string, string>()
  for (const part of content.split(';')) {
    const [name, ...values] = part.trim().split(/\s+/)
    if (name) map.set(name, values.join(' '))
  }
  return map
}

describe('index.html CSP', () => {
  it('test_img_src_is_unchanged', () => {
    expect(directives().get('img-src')).toBe("'self' data: blob:")
  })

  it('test_frame_src_allows_blob_and_the_picker_origins', () => {
    const csp = directives()
    expect(csp.get('frame-src')).toBe(
      'blob: https://docs.google.com https://content.googleapis.com https://accounts.google.com'
    )
    expect(csp.get('frame-src')).not.toContain('*')
    expect(csp.get('img-src')).toBe("'self' data: blob:")
  })

  it('test_no_script_or_default_src_is_added', () => {
    const csp = directives()
    expect(csp.has('script-src')).toBe(false)
    expect(csp.has('default-src')).toBe(false)
  })
})
