import { api } from '../../shared/api/http'

const root = '/discussions'
const path = id => root + '/' + encodeURIComponent(id)
export const listDiscussions = params => api.get(root + '?' + new URLSearchParams(params))
export const createDiscussion = data => api.post(root, data)
export const getDiscussion = (id, page) => api.get(path(id) + '?page=' + page)
export const saveVote = (id, data) => api.put(path(id) + '/vote', data)
export const listAnswers = (id, page) => api.get(path(id) + '/answers?page=' + page)
export const postComment = (id, body) => api.post(path(id) + '/comments', { body })
export const removeComment = (id, cid) => api.delete(path(id) + '/comments/' + encodeURIComponent(cid))
export const closeDiscussion = (id, conclusion) => api.put(path(id) + '/close', { conclusion })
export const pinDiscussion = (id, pinned) => api.put(path(id) + '/pin', { pinned })
export const deleteDiscussion = id => api.delete(path(id))
