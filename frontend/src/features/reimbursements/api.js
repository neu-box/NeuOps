/** Reimbursement records, summaries, attachments and exports. */
import { api } from '../../shared/api/http'

export const listReimbursements = (query, options) => api.get(
  `/reimbursements?${query}`, options)
export const getSummary = query => api.get(`/reimbursements/summary?${query}`)
export const getReimbursement = (recordId, options) => api.get(
  `/reimbursements/${encodeURIComponent(recordId)}`, options)
export const createReimbursement = (body, options) => api.post('/reimbursements', body, options)
export const updateReimbursement = (recordId, body, options) => api.put(
  `/reimbursements/${encodeURIComponent(recordId)}`, body, options)
export const deleteReimbursement = recordId => api.delete(
  `/reimbursements/${encodeURIComponent(recordId)}`)
export const uploadAttachment = (recordId, formData, options) => api.post(
  `/reimbursements/${encodeURIComponent(recordId)}/attachments`, formData, options)
export const deleteAttachment = (recordId, attachmentId) => api.delete(
  `/reimbursements/${encodeURIComponent(recordId)}/attachments/`
  + encodeURIComponent(attachmentId))
export const exportPath = format => `/reimbursements/export.${format}`
export const downloadExport = (format, query) => api.get(
  `${exportPath(format)}?${query}`, { raw: true })
