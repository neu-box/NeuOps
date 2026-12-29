/** Task submission, queue, detail, log and deletion endpoints. */
import { api } from '../../shared/api/http'

export const submitCommand = body => api.post('/tasks', body)
export const submitScript = formData => api.post('/tasks', formData)
export const listMainQueue = nodeId => api.get(
  `/tasks?node_id=${encodeURIComponent(nodeId)}`)
export const listMyQueue = nodeId => api.get(
  nodeId
    ? `/tasks/mine?node_id=${encodeURIComponent(nodeId)}`
    : '/tasks/mine')
export const getTask = (taskId, nodeId) => api.get(
  `/tasks/${encodeURIComponent(taskId)}?node_id=${encodeURIComponent(nodeId)}`)
export const getTaskLog = (taskId, nodeId, params = {}) => {
  const query = new URLSearchParams({ node_id: nodeId, ...params })
  return api.get(`/tasks/${encodeURIComponent(taskId)}/log?${query}`)
}
export const taskLogPath = (taskId, nodeId) =>
  `/tasks/${encodeURIComponent(taskId)}/log?node_id=${encodeURIComponent(nodeId)}&raw=1`
export const getTaskLogText = (taskId, nodeId, onProgress, signal, offset = 0) =>
  api.getTextWithProgress(taskLogPath(taskId, nodeId) + (offset ? `&offset=${offset}&limit=2147483647` : ""), onProgress, signal)
export const deleteTasks = body => api.delete('/tasks', body)
