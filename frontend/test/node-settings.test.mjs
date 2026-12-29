import assert from 'node:assert/strict'
import { changes, draftFrom, groupCards } from '../src/features/nodes/settings.js'

const config = {
  policy: 'preemptive', pending_policy: 'window',
  idle: { enabled: true, timeout_seconds: 900, warmup_seconds: 600, warning_seconds: 300,
    sample_interval_seconds: 30, utilization_threshold_percent: 1 },
  protection: { revision: 3, mode: 'manual', active: [0], pending: [3], target: [0, 3] },
}
const draft = draftFrom(config)
assert.equal(draft.policy, 'window')
assert.equal(draft.minutes, 15)
assert.deepEqual(draft.cards, [0, 3])
draft.cards.reverse()
assert.deepEqual(changes(config, draft), { revision: 3 })
draft.policy = 'fifo'
assert.deepEqual(changes(config, draft), { revision: 3, policy: 'fifo' })
draft.enabled = false
draft.mode = 'off'
assert.deepEqual(changes(config, draft), {
  revision: 3, policy: 'fifo', protected_devices: 'off', idle: { timeout_seconds: 0 },
})
assert.deepEqual(changes(config, { ...draftFrom(config), minutes: 20, cards: [2] }),
  { revision: 3, protected_devices: [2], idle: { timeout_seconds: 1200 } })
assert.deepEqual(groupCards([{ id: 0, numa: 0 }, { id: 1, numa: null }, { id: 3, numa: 0 }]),
  [['NUMA 0', [0, 3]], ['拓扑未知', [1]]])
