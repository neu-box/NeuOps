export const policies = {
  window: ['Window', '优先级调度，允许有限时间内回填'],
  fifo: ['FIFO', '严格按入队顺序分配设备'],
  preemptive: ['抢占式', '多卡等待时允许回填，被抢占的任务从头重跑'],
}
export const modes = { auto: '自动选择', manual: '手动指定', off: '关闭' }

export function groupCards(devices) {
  const groups = new Map()
  for (const d of devices) {
    const label = d.numa == null || d.numa < 0 ? '拓扑未知' : `NUMA ${d.numa}`
    if (!groups.has(label)) groups.set(label, [])
    groups.get(label).push(d.id)
  }
  return [...groups]
}

export function draftFrom(config) {
  const { idle, protection } = config
  return {
    policy: config.pending_policy || config.policy, mode: protection.mode,
    cards: [...protection.target], enabled: idle.enabled,
    minutes: idle.timeout_seconds / 60 || 15,
    warmup: idle.warmup_seconds / 60, warning: idle.warning_seconds / 60,
    interval: idle.sample_interval_seconds, threshold: idle.utilization_threshold_percent,
  }
}

// Send changed fields only. A policy edit must not freeze unrelated worker.env defaults.
export function changes(config, draft) {
  const old = draftFrom(config)
  const patch = { revision: config.protection.revision }
  if (old.policy !== draft.policy) patch.policy = draft.policy
  const idle = {}
  if (draft.enabled !== old.enabled || (draft.enabled && draft.minutes !== old.minutes))
    idle.timeout_seconds = draft.enabled ? draft.minutes * 60 : 0
  for (const [key, field, unit] of [
    ['warmup', 'warmup_seconds', 60], ['warning', 'warning_seconds', 60],
    ['interval', 'sample_interval_seconds', 1], ['threshold', 'utilization_threshold_percent', 1],
  ]) {
    if (draft[key] !== old[key]) idle[field] = draft[key] * unit
  }
  if (Object.keys(idle).length) patch.idle = idle
  if (draft.mode !== old.mode || (draft.mode === 'manual' &&
    (draft.cards.length !== old.cards.length || draft.cards.some(id => !old.cards.includes(id))))) {
    patch.protected_devices = draft.mode === 'manual' ? draft.cards : draft.mode
  }
  return patch
}
