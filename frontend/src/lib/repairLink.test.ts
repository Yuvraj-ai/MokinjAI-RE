import { describe, expect, it } from 'vitest'
import { repairSessionPath } from './repairLink'

describe('repairSessionPath', () => {
  it('links a repair row to its session in the Playground', () => {
    expect(
      repairSessionPath({ agent_id: 'a1', repair: { message_id: 'm1', session_id: 's1' } }),
    ).toBe('/playground?agent=a1&session=s1')
  })
  it('returns null for rows that are not repairs or lack an agent', () => {
    expect(repairSessionPath({ agent_id: 'a1', repair: null })).toBeNull()
    expect(repairSessionPath({ agent_id: null, repair: { message_id: 'm', session_id: 's' } })).toBeNull()
  })
})
