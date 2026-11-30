import { vi, type Mock } from 'vitest'

/**
 * Replaces URL.createObjectURL / revokeObjectURL (absent in jsdom) with a counter that
 * returns `blob:1`, `blob:2`, ... and a spy, so tests can see what was created and revoked.
 */
export function installBlobUrlSpies(): { create: Mock; revoke: Mock; restore: () => void } {
  const originalCreate = URL.createObjectURL
  const originalRevoke = URL.revokeObjectURL
  let counter = 0
  const create = vi.fn<(blob: Blob | MediaSource) => string>(() => `blob:${++counter}`)
  const revoke = vi.fn<(url: string) => void>()
  URL.createObjectURL = create
  URL.revokeObjectURL = revoke
  return {
    create,
    revoke,
    restore() {
      URL.createObjectURL = originalCreate
      URL.revokeObjectURL = originalRevoke
    },
  }
}
