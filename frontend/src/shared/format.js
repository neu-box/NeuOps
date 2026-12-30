/** 通用格式化工具（从旧版前端移植） */

export function formatBytes(bytes) {
  if (!bytes || bytes === 0) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0, val = bytes
  while (val >= 1024 && i < units.length - 1) { val /= 1024; i++ }
  return val >= 100 ? `${Math.round(val)} ${units[i]}` : `${val.toFixed(1)} ${units[i]}`
}

/** Worker 的 idle_cpu 上报百分比(0-100)；≤100 视为百分比 */
export function isIdlePercent(cpuIdle) {
  return typeof cpuIdle === 'number' && cpuIdle <= 100
}

export function formatCpu(cpuIdle, cpuTotal) {
  if (!cpuTotal) return '? / ? 核'
  if (isIdlePercent(cpuIdle)) {
    const used = ((100 - cpuIdle) / 100) * cpuTotal
    return `${used.toFixed(1)} / ${cpuTotal} 核`
  }
  return `${cpuTotal - cpuIdle} / ${cpuTotal} 核`
}

export function cpuUsedPercent(cpuIdle, cpuTotal) {
  if (!cpuTotal) return 0
  if (isIdlePercent(cpuIdle)) return 100 - cpuIdle
  return ((cpuTotal - cpuIdle) / cpuTotal) * 100
}

export function memUsedPercent(idle, total) {
  if (!total) return 0
  return ((total - idle) / total) * 100
}

// NeuOps/Worker return Unix seconds; sub2api returns RFC 3339 date strings.
export function parseTime(value) {
  if (value == null || (typeof value === 'string' && !value.trim())) return null
  let d
  if (typeof value === 'number' ||
      (typeof value === 'string' && /^[+-]?\d+(?:\.\d+)?$/.test(value.trim()))) {
    const n = Number(value)
    if (!Number.isFinite(n)) return null
    d = new Date(Math.abs(n) < 1e12 ? n * 1000 : n)
  } else if (typeof value === 'string') {
    d = new Date(value)
  } else {
    return null
  }
  return Number.isFinite(d.getTime()) ? d : null
}

export function formatTime(ts) {
  const d = parseTime(ts)
  if (!d) return '—'
  const pad = n => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ` +
    `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

export function formatTimeShort(ts) {
  const d = parseTime(ts)
  if (!d) return '—'
  const pad = n => String(n).padStart(2, '0')
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** 终端 \r 处理：每行只保留最后一个 \r 之后的内容 */
export function handleCR(text) {
  if (!text || text.indexOf('\r') < 0) return text
  return text.split('\n').map(line => {
    const idx = line.lastIndexOf('\r')
    return idx >= 0 ? line.substring(idx + 1) : line
  }).join('\n')
}

export function statusLabel(s) {
  const map = { queued: '排队中', running: '执行中', completed: '已完成', failed: '失败' }
  return map[s] || s
}

/** 多行命令（支持 \ 续行）→ && 拼接后的单条命令 */
export function joinCommandLines(raw) {
  const lines = String(raw || '').trim()
    .split('\n').map(s => s.trim()).filter(s => s !== '')
  const commands = []
  let buf = ''
  for (const line of lines) {
    if (line.endsWith('\\')) {
      buf += (buf ? ' ' : '') + line.slice(0, -1).trim()
    } else if (buf) {
      buf += ' ' + line
      commands.push(buf)
      buf = ''
    } else {
      commands.push(line)
    }
  }
  if (buf) commands.push(buf)
  return commands.join(' && ')
}

/** "4G" / "512M" → GB 数值 */
export function memToGB(raw) {
  const m = String(raw || '0').match(/^(\d+(?:\.\d+)?)([MGmg])?$/)
  if (!m) return 0
  const n = parseFloat(m[1])
  if ((m[2] || '').toLowerCase() === 'm') return Math.round(n / 1024 * 10) / 10
  return n
}

export function estimatedRuntimeText(minutes) {
  const value = Number(minutes)
  return Number.isInteger(value) && value > 0 ? `${value} 分钟` : '未设置'
}

/** 指定卡号时 Worker 会把 device_num 设为 0，优先按卡号或实际设备列表计数。 */
export function taskDeviceCount(task) {
  if (!task || typeof task !== 'object') return 0
  const ids = Array.isArray(task.device_ids)
    ? task.device_ids.filter(value => value != null && String(value).trim() !== '')
    : []
  if (ids.length) return ids.length
  if (Array.isArray(task.devices) && task.devices.length) return task.devices.length
  const count = Number(task.device_num)
  return Number.isFinite(count) && count > 0 ? count : 0
}

export function etaText(eta) {
  if (eta == null) return ''
  if (eta >= 60) {
    const h = Math.floor(eta / 60)
    const m = eta % 60
    return `⏳ ~${h}h${m > 0 ? m + 'm' : ''}`
  }
  return eta > 0 ? `⏳ ~${eta}min` : '⏳ 即将执行'
}

function compactDuration(seconds) {
  if (seconds == null || seconds === '') return '未知'
  const value = Number(seconds)
  if (!Number.isFinite(value) || value < 0) return '未知'
  const total = Math.round(value)
  if (total >= 3600) {
    const h = Math.floor(total / 3600)
    const m = Math.floor((total % 3600) / 60)
    return `${h}h${m > 0 ? m + 'm' : ''}`
  }
  if (total >= 60) return `${Math.floor(total / 60)}m${total % 60 > 0 ? total % 60 + 's' : ''}`
  return `${total}s`
}

export function durationText(seconds) {
  return compactDuration(seconds)
}

/** Presentation only: submissions, reruns and the API retain the full command. */
export function truncateCommand(command, limit = 120) {
  const text = String(command ?? '').replace(/\s+/g, ' ').trim()
  const chars = Array.from(text)
  return chars.length > limit ? chars.slice(0, limit).join('') + '…' : text
}

/** Worker 的持卡任务持续空闲倒计时；旧响应没有该字段时返回空串。 */
export function idleWatchdogText(watchdog) {
  if (!watchdog || !watchdog.phase) return ''
  const observed = compactDuration(watchdog.observed_idle_seconds)
  const remaining = compactDuration(watchdog.remaining_seconds)
  switch (watchdog.phase) {
    case 'warning':
      return `⚠ ${observed === '未知' ? '空闲时长未知' : `已空闲 ${observed}`}，${remaining === '未知' ? '回收时间未知' : `${remaining}后回收`}`
    case 'idle':
      return observed === '未知' ? '空闲时长未知' : `空闲 ${observed}`
    case 'terminating':
      return '持续空闲回收中'
    case 'unknown':
      return '空闲状态未知'
    default:
      return ''
  }
}

export function downloadText(filename, text, mime = 'text/plain') {
  const blob = new Blob([text], { type: `${mime};charset=utf-8` })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  document.body.removeChild(a)
  URL.revokeObjectURL(url)
}

export function safeFilename(name) {
  return (name || 'file').replace(/[\\/:*?"<>|]/g, '-').substring(0, 60)
}

/** 设备遥测展示：null/缺失一律"未知"，不能当成 0。 */

export function formatDeviceMegabytes(mb) {
  if (mb == null || !Number.isFinite(Number(mb))) return '未知'
  const value = Number(mb)
  if (value >= 1024) return `${(value / 1024).toFixed(1)} GB`
  return `${Math.round(value)} MB`
}

export function deviceMemoryLabel(card) {
  if (!card || card.memory_total_mb == null || card.memory_used_mb == null) {
    return '显存未知'
  }
  const pct = card.memory_used_percent
  const percent = pct == null || !Number.isFinite(Number(pct))
    ? '占比未知'
    : `${Number(pct).toFixed(1)}%`
  return `${formatDeviceMegabytes(card.memory_used_mb)} / ` +
    `${formatDeviceMegabytes(card.memory_total_mb)}（${percent}）`
}

export function deviceUtilizationLabel(card) {
  const value = card?.utilization_percent
  if (value == null || !Number.isFinite(Number(value))) return '利用率未知'
  return `利用率 ${Number(value).toFixed(1)}%`
}

export function deviceTelemetryState(card) {
  if (!card) return '状态未知'
  if (card.protected === true) {
    if (Array.isArray(card.reservations) && card.reservations.length) {
      return '保护池 · 已分配'
    }
    if (card.protected_idle === true) return '保护池 · 空闲'
    if (card.protected_idle === false) return '保护池 · 忙'
    return '保护池 · 状态未知'
  }
  if (Array.isArray(card.reservations) && card.reservations.length) {
    return '已预留'
  }
  if (card.scheduler_free === true) return '可分配'
  if (card.scheduler_free === false) return '占用中'
  return '状态未知'
}

export function deviceProcessSummary(card) {
  if (!card || card.processes_known !== true) return '用户未知'
  const processes = Array.isArray(card.processes) ? card.processes : []
  if (!processes.length) {
    return card.processes_coverage === 'compute'
      ? '无可见计算进程'
      : '无可见进程'
  }
  const shown = processes.slice(0, 3).map(process => {
    const pid = `pid ${process.pid}`
    if (process.user) return `${process.user}（${pid}）`
    if (process.uid != null) return `uid ${process.uid}（${pid}）`
    return pid
  })
  const more = processes.length > 3 ? ` 等 ${processes.length} 个` : ''
  const coverage = card.processes_coverage === 'compute'
    ? '（仅计算进程）'
    : ''
  return shown.join('，') + more + coverage
}

export function deviceReservationSummary(card) {
  const reservations = Array.isArray(card?.reservations) ? card.reservations : []
  if (!reservations.length) return '无'
  const kind = value => value === 'task'
    ? '任务'
    : value === 'session' ? '终端' : '沙盒'
  return reservations
    .map(item => `${item.owner || '未知用户'}（${kind(item.kind)}）`)
    .join('，')
}

/** 单个进程的完整展示行（供展开列表使用，不截断用户/PID）。 */
export function deviceProcessLabel(process) {
  if (!process) return '未知进程'
  const parts = []
  if (process.user) parts.push(`${process.user}（pid ${process.pid}）`)
  else if (process.uid != null) parts.push(`uid ${process.uid}（pid ${process.pid}）`)
  else parts.push(`pid ${process.pid}`)
  if (process.name) parts.push(process.name)
  if (process.memory_mb != null) parts.push(`显存 ${formatDeviceMegabytes(process.memory_mb)}`)
  if (process.alive === false) parts.push('已退出')
  return parts.join(' · ')
}

export function taskSummary(task) {
  const cmd = task.script_name || task.command || ''
  return cmd.match(/(?:^|[\s/])([^/\s'"]+\.(?:py|sh))(?=\s|$|['"])/)?.[1] || truncateCommand(cmd) || task.task_id
}
