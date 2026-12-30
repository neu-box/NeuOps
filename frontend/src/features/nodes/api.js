/** Node pool status, config and sandbox endpoints. */
import { api } from '../../shared/api/http'

export const getAllNodes = (refresh = false) => api.post(
  '/nodes/get_all_nodes', refresh ? { refresh: true } : {})
export const getNodeConfig = () => api.get('/nodes/config')
export const addNodeConfig = body => api.post('/nodes/config/add', body)
export const removeNodeConfig = name => api.post('/nodes/config/remove', { name })
export const listSandboxes = nodeId => api.get(
  `/nodes/${encodeURIComponent(nodeId)}/sandboxes`)
export const queryNodeStatus = nodeId => api.get(
  `/nodes/${encodeURIComponent(nodeId)}/status`)

const runtimePath = id => `/nodes/${encodeURIComponent(id)}/runtime`
export const getRuntime = id => api.get(runtimePath(id))
export const updateRuntime = (id, patch) => api.patch(runtimePath(id), patch)
export const resetRuntime = (id, revision) => api.post(runtimePath(id) + '/reset', { revision })
