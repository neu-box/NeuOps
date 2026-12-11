/** Authentication, profile and per-node credential endpoints. */
import { api } from '../../shared/api/http'

export const registrationStatus = () => api.get('/auth/register')
export const updateEmail = email => api.put('/auth/email', { email })
export const changePassword = (oldPassword, newPassword) => api.put(
  '/auth/password', { old_password: oldPassword, new_password: newPassword })
export const listCredentials = () => api.get('/auth/credentials')
export const saveCredential = (nodeName, body) => api.put(
  `/auth/credentials/${encodeURIComponent(nodeName)}`, body)
export const revealCredential = nodeName => api.get(
  `/auth/credentials/${encodeURIComponent(nodeName)}/password`)
export const deleteCredential = nodeName => api.delete(
  `/auth/credentials/${encodeURIComponent(nodeName)}`)
