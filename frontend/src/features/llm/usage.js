const currency = new Intl.NumberFormat('en-US', {
  style: 'currency', currency: 'USD', minimumFractionDigits: 2, maximumFractionDigits: 6,
})
const timestamp = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium',
})

export function usageTime(value) {
  const date = value ? new Date(value) : null
  return date && Number.isFinite(date.getTime()) ? timestamp.format(date) : '—'
}

export function usageNumber(value) {
  return Number.isFinite(value) ? value.toLocaleString('en-US') : '—'
}

export function usageCost(value) {
  if (!Number.isFinite(value)) return '—'
  if (value > 0 && value < 0.000001) return '<$0.000001'
  return currency.format(value)
}

export function usageShare(mine, pool) {
  // The two upstream snapshots may arrive out of sync.
  if (!Number.isFinite(mine) || !Number.isFinite(pool) || pool <= 0 || mine < 0 || mine > pool) return null
  return mine / pool * 100
}

export function shareText(percent) {
  if (percent == null) return '—'
  if (percent > 0 && percent < 0.01) return '<0.01%'
  return percent.toLocaleString('en-US', { maximumFractionDigits: 2 }) + '%'
}
