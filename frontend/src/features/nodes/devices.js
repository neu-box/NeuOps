// 旧 Worker 只有 dev_status，遥测中单独出现的卡仅供查看。
export function nodeDevices(node) {
  const cards = new Map()
  for (const raw of Object.keys(node.dev_status || {})) {
    const minor = Number(raw)
    if (Number.isInteger(minor) && minor >= 0) {
      const busy = node.dev_status[raw]
      cards.set(minor, { minor, scheduler_free: busy === 0 ? true : busy === 1 ? false : null })
    }
  }
  const devices = node.device_telemetry?.devices
  for (const card of Array.isArray(devices) ? devices : []) {
    const minor = Number(card.minor)
    if (card.minor != null && Number.isInteger(minor) && minor >= 0) cards.set(minor, { ...card, minor })
  }
  return [...cards.values()].sort((a, b) => a.minor - b.minor)
}

export function canSelectDevice(node, card) {
  return node.status === 'online'
    && Object.hasOwn(node.dev_status || {}, String(card.minor))
    && card.mapping_certain !== false && !card.identity_ambiguous
}

export function telemetryNote(node) {
  const value = node.device_telemetry
  if (!value) return ''
  if (value.available !== true) return '设备指标暂不可用'
  if (value.stale === true) {
    const age = Number(value.age_seconds)
    return Number.isFinite(age) ? `数据可能过期（${Math.round(age)} 秒前）` : '数据可能过期'
  }
  return ''
}

export function deviceStateClass(card) {
  if (card?.protected === true) {
    if (card?.protected_idle === true) return 'protected-idle'
    if (card?.protected_idle === false) return 'protected-busy'
    return 'unknown'
  }
  if (card?.scheduler_free === true) return 'free'
  if (card?.scheduler_free === false) return 'busy'
  return 'unknown'
}
