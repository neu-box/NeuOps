/**
 * 报账附件待上传队列的纯前端逻辑。
 *
 * 浏览器只做提前检查（扩展名/大小/数量）以改善体验；服务端仍按真实文件
 * 签名、单文件大小和每条记录数量做最终校验。这里不发送任何请求。
 */

export const DEFAULT_LIMITS = Object.freeze({
  max_file_bytes: 10 * 1024 * 1024,
  max_attachments: 10,
})

export const ACCEPT_ATTRIBUTE = '.pdf,.jpg,.jpeg,.png,.webp,'
  + 'application/pdf,image/jpeg,image/png,image/webp'
export const WORD_ACCEPT_ATTRIBUTE = '.doc,.docx,application/msword,'
  + 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
export const ATTACHMENT_LABELS = Object.freeze({
  invoice: '发票', payment: '支付凭证', travel_approval: '因公出差审批表', itinerary: '行程单',
})

export const ALLOWED_EXTENSIONS = Object.freeze([
  'pdf', 'jpg', 'jpeg', 'png', 'webp',
])
export const ALLOWED_MIME_TYPES = Object.freeze([
  'application/pdf', 'image/jpeg', 'image/png', 'image/webp',
])

let queueSeq = 0

export function normalizeLimits(raw) {
  const bytes = Number(raw?.max_file_bytes)
  const count = Number(raw?.max_attachments)
  return {
    max_file_bytes: Number.isFinite(bytes) && bytes > 0
      ? Math.floor(bytes) : DEFAULT_LIMITS.max_file_bytes,
    max_attachments: Number.isFinite(count) && count > 0
      ? Math.floor(count) : DEFAULT_LIMITS.max_attachments,
  }
}

export function fileExtension(name) {
  const match = /\.([A-Za-z0-9]+)$/.exec(String(name || ''))
  return match ? match[1].toLowerCase() : ''
}

export function isPreviewableFile(file) {
  const type = String(file?.type || '').toLowerCase()
  if (['image/jpeg', 'image/png', 'image/webp'].includes(type)) return true
  return ['jpg', 'jpeg', 'png', 'webp'].includes(
    fileExtension(file?.name))
}

/** Return a user-facing error, or '' when the file passes client checks. */
export function fileValidationError(file, limits, existingCount, kind = 'invoice') {
  if (!file) return '请选择要上传的 PDF、JPEG、PNG 或 WebP 文件'
  const extension = fileExtension(file.name)
  const type = String(file.type || '').toLowerCase()
  const wordAllowed = kind === 'travel_approval' && ['doc', 'docx'].includes(extension)
  if (!ALLOWED_EXTENSIONS.includes(extension)
      && !ALLOWED_MIME_TYPES.includes(type) && !wordAllowed) {
    return kind === 'travel_approval'
      ? '审批表仅支持 Word、PDF、JPEG、PNG 或 WebP 文件'
      : '仅支持 PDF、JPEG、PNG 或 WebP 文件'
  }
  const size = Number(file.size)
  if (Number.isFinite(size) && size > limits.max_file_bytes) {
    const mb = Math.max(1, Math.round(limits.max_file_bytes / 1024 / 1024))
    return `文件过大（单个文件最多 ${mb}MB）`
  }
  if (existingCount >= limits.max_attachments) {
    return `每条记录最多 ${limits.max_attachments} 个附件`
  }
  return ''
}

export function createQueueItem(file, kind, objectUrlFactory = null) {
  let previewUrl = ''
  if (isPreviewableFile(file)) {
    const factory = objectUrlFactory
      || (typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function'
        ? URL.createObjectURL.bind(URL) : null)
    if (factory) previewUrl = factory(file)
  }
  return {
    key: `pending-${++queueSeq}`,
    file,
    name: String(file.name || '未命名文件'),
    size: Number(file.size) || 0,
    kind: Object.hasOwn(ATTACHMENT_LABELS, kind) ? kind : 'invoice',
    status: 'pending',
    error: '',
    previewUrl,
    previewable: !!previewUrl,
  }
}

export function releaseQueueItem(item) {
  if (!item || !item.previewUrl) return
  const url = item.previewUrl
  item.previewUrl = ''
  if (typeof URL !== 'undefined' && typeof URL.revokeObjectURL === 'function') {
    URL.revokeObjectURL(url)
  }
}

export function releaseQueue(items) {
  for (const item of items || []) releaseQueueItem(item)
}
