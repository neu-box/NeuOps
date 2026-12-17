/** Shared LLM account pool, personal keys and Codex setup endpoints. */
import { api } from '../../shared/api/http'

export const getService = () => api.get('/integrations/sub2api/service')
export const getAccount = () => api.get('/integrations/sub2api/account')
export const getWeeklyQuota = (admin, signal) => api.get(
  admin ? '/integrations/sub2api/admin/weekly-quota' : '/integrations/sub2api/weekly-quota',
  { signal })
const usagePath = userId => userId == null
  ? '/integrations/sub2api/usage'
  : `/integrations/sub2api/admin/users/${encodeURIComponent(userId)}/usage`
export const getUsageSummary = (signal, adminUserId) => api.get(
  usagePath(adminUserId) + '/summary', { signal })
export const getUsage = (days, page, signal, adminUserId) => api.get(
  usagePath(adminUserId) + '?' + new URLSearchParams({ days, page }), { signal })
export const getKeys = () => api.get('/integrations/sub2api/keys')
export const createKey = body => api.post('/integrations/sub2api/keys', body)
export const deleteKey = keyId => api.delete(
  `/integrations/sub2api/keys/${encodeURIComponent(keyId)}`)

const codexQuery = ({ keyId, baseUrl, includeSecret = false }) => {
  const params = new URLSearchParams({
    key_id: String(keyId),
    base_url: baseUrl,
  })
  if (includeSecret) params.set('include_secret', '1')
  return `/integrations/sub2api/codex-config?${params.toString()}`
}
export const getCodexConfig = (options) => api.get(codexQuery(options))
export const getCodexSetupScript = ({ keyId, baseUrl }) => api.get(
  `/integrations/sub2api/codex-setup.sh?`
  + new URLSearchParams({ key_id: String(keyId), base_url: baseUrl }),
  { raw: true })

export const adminGetService = () => api.get('/integrations/sub2api/admin/service')
export const adminSaveService = baseUrl => api.put(
  '/integrations/sub2api/admin/service', { base_url: baseUrl })
export const adminGetConnection = () => api.get(
  '/integrations/sub2api/admin/connection')
export const adminConnect = (email, password) => api.post(
  '/integrations/sub2api/admin/connect', { email, password })
export const adminDisconnect = () => api.post(
  '/integrations/sub2api/admin/disconnect')
export const adminListUsers = query => api.get(
  `/integrations/sub2api/admin/users?${query}`)
export const adminListGroups = () => api.get('/integrations/sub2api/admin/groups')
export const adminListLinks = () => api.get('/integrations/sub2api/admin/links')
export const adminUpdateUser = (userId, body) => api.put(
  `/integrations/sub2api/admin/users/${userId}`, body)
export const adminResolveLink = localUserId => api.post(
  `/integrations/sub2api/admin/links/${encodeURIComponent(localUserId)}/resolve`)
export const adminBindLink = (localUserId, body) => api.post(
  `/integrations/sub2api/admin/links/${encodeURIComponent(localUserId)}/bind`,
  body)
export const adminDeleteLink = localUserId => api.delete(
  `/integrations/sub2api/admin/links/${encodeURIComponent(localUserId)}`)
