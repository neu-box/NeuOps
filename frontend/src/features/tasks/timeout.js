// Matches Neubox's optional execution timeout (seconds); queue wait is excluded.
export const MAX_TIMEOUT_SECONDS = 10 * 365 * 24 * 60 * 60

export function timeoutParams(raw) {
  if (raw == null || (typeof raw === 'string' && !raw.trim())) return {}
  const seconds = Number(raw)
  if (!['string', 'number'].includes(typeof raw) || !Number.isFinite(seconds)
      || seconds <= 0 || seconds > MAX_TIMEOUT_SECONDS) {
    throw new Error('执行超时必须是大于 0 的秒数，且不超过 10 年')
  }
  return { timeout: seconds }
}
