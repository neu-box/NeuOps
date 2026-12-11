/** Administrator user-management endpoints. */
import { api } from '../../shared/api/http'

export const listUsers = () => api.get('/admin/users')
export const createUser = body => api.post('/admin/users', body)
export const updateUser = (userId, body) => api.put(`/admin/users/${userId}`, body)
export const resetUserPassword = (userId, password) => api.post(
  `/admin/users/${userId}/password`, { password })
