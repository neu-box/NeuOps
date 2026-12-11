/**
 * Reimbursement detail/new-record editor.
 *
 * Owns form state, record loading, save/submit and the multi-file upload queue
 * (including retry and route-cancellation semantics).  The page keeps only
 * layout/template.  Dependencies are injected so the existing Vue setup tests
 * can keep controlling the API, router and store without module mocking.
 */
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'

export function useReimbursementEditor({
  route,
  router,
  toast,
  authRO,
  api,
  uploads,
}) {
  const {
    getReimbursement, createReimbursement, updateReimbursement,
    uploadAttachment, deleteAttachment, deleteReimbursement,
  } = api
  const {
    ACCEPT_ATTRIBUTE, WORD_ACCEPT_ATTRIBUTE, ATTACHMENT_LABELS,
    DEFAULT_LIMITS, createQueueItem, fileValidationError,
    normalizeLimits, releaseQueue, releaseQueueItem,
  } = uploads

  const user = computed(() => authRO.user)

  const record = ref(null)
  const loading = ref(false)
  const saving = ref('')
  const notFound = ref(false)
  const errorMsg = ref('')
  const uploadKind = ref('invoice')
  const pending = ref([])
  const selectionError = ref('')
  const uploadNotice = ref('')
  const fileInput = ref(null)
  const preview = ref(null)
  const deleting = ref(false)
  const attachmentDeleting = ref('')
  const limits = ref({ ...DEFAULT_LIMITS })
  const uploadState = reactive({
    active: false,
    current: '',
    done: 0,
    total: 0,
  })

  let loadGeneration = 0
  let saveGeneration = 0
  let loadController = null
  let saveController = null

  const form = reactive({
    name: '',
    student_id: '',
    project_group: '',
    title: '',
    amount: '',
    expense_date: '',
    category: '',
    invoice_number: '',
    note: '',
  })

  const categories = ['差旅', '交通', '餐饮', '住宿', '办公', '设备', '耗材', '其他']

  const routeIsNew = computed(() => route.name === 'reimbursement-new')
  const isNew = computed(() => routeIsNew.value && !record.value)
  const busy = computed(() => !!saving.value || uploadState.active
    || !!deleting.value || !!attachmentDeleting.value)
  const canEdit = computed(() => record.value
    ? !!record.value.can_edit : routeIsNew.value)
  const isAdminViewer = computed(() => !!record.value && !record.value.is_owner
    && user.value?.role === 'admin')
  const status = computed(() => record.value?.status
    || (isNew.value ? 'draft' : ''))
  const attachments = computed(() => record.value?.attachments || [])
  const invoices = computed(() => attachments.value.filter(a => a.kind === 'invoice'))
  const payments = computed(() => attachments.value.filter(a => a.kind === 'payment'))
  const isTravel = computed(() => form.category.trim() === '差旅')
  const requiredKinds = computed(() => ['invoice', 'payment',
    ...(isTravel.value ? ['travel_approval'] : []),
    ...(form.category.trim() === '交通' ? ['itinerary'] : []),
  ])
  const attachmentGroups = computed(() => Object.entries(ATTACHMENT_LABELS)
    .map(([kind, label]) => ({ kind, label,
      required: requiredKinds.value.includes(kind),
      items: attachments.value.filter(a => a.kind === kind),
    })).filter(group => group.required || group.items.length))
  const fileAccept = computed(() => ACCEPT_ATTRIBUTE
    + (uploadKind.value === 'travel_approval' ? `,${WORD_ACCEPT_ATTRIBUTE}` : ''))

  function applyLimits(raw) {
    if (raw) limits.value = normalizeLimits(raw)
  }

  function applyRecord(data) {
    record.value = data
    form.name = data.name || ''
    form.student_id = data.student_id || ''
    form.project_group = data.project_group || ''
    form.title = data.title || ''
    form.amount = data.amount || ''
    form.expense_date = data.expense_date || ''
    form.category = data.category || ''
    form.invoice_number = data.invoice_number || ''
    form.note = data.note || ''
  }

  function resetForm() {
    Object.assign(form, {
      name: '', student_id: '', project_group: '', title: '', amount: '', expense_date: '',
      category: '', invoice_number: '', note: '',
    })
  }

  function clearQueue() {
    releaseQueue(pending.value)
    pending.value = []
    selectionError.value = ''
    uploadState.active = false
    uploadState.current = ''
    uploadState.done = 0
    uploadState.total = 0
  }

  function resetNewState() {
    record.value = null
    notFound.value = false
    errorMsg.value = ''
    uploadNotice.value = ''
    preview.value = null
    loading.value = false
    limits.value = { ...DEFAULT_LIMITS }
    resetForm()
  }

  /**
   * Load the record for the current route. A just-created record is reused
   * when router.replace moves from /new to /reimbursements/<id>: that must not
   * clear the form or a still-pending upload queue after a partial failure.
   */
  async function load() {
    const routeId = route.params.id
    if (!routeIsNew.value && record.value
        && String(record.value.id) === String(routeId)) {
      return
    }

    const generation = ++loadGeneration
    saveGeneration += 1
    if (saveController) {
      saveController.abort()
      saveController = null
    }
    if (loadController) loadController.abort()
    loadController = null

    clearQueue()
    uploadNotice.value = ''
    preview.value = null
    errorMsg.value = ''
    selectionError.value = ''
    saving.value = ''

    if (routeIsNew.value) {
      resetNewState()
      return
    }

    record.value = null
    resetForm()
    notFound.value = false
    limits.value = { ...DEFAULT_LIMITS }
    loading.value = true
    const controller = new AbortController()
    loadController = controller
    try {
      const data = await getReimbursement(routeId, {
        signal: controller.signal,
      })
      if (generation !== loadGeneration) return
      applyRecord(data.reimbursement)
      applyLimits(data.limits)
    } catch (e) {
      if (generation !== loadGeneration || e?.name === 'AbortError') return
      if (e.status === 404) notFound.value = true
      else errorMsg.value = e.message
    } finally {
      if (generation === loadGeneration) loading.value = false
      if (loadController === controller) loadController = null
    }
  }

  function payload(statusValue) {
    return {
      name: form.name,
      student_id: form.student_id,
      project_group: form.project_group,
      title: form.title,
      amount: form.amount,
      expense_date: form.expense_date,
      category: form.category,
      invoice_number: form.invoice_number,
      note: form.note,
      status: statusValue,
    }
  }

  function clientValidation(statusValue) {
    for (const item of pending.value) {
      const error = fileValidationError(item.file, limits.value, 0, item.kind)
      if (error) return `${item.name}：${error}`
    }
    if (statusValue !== 'submitted') {
      if (form.amount.trim() && !/^\d+(?:\.\d{1,2})?$/.test(form.amount.trim())) {
        return '金额必须是非负数，最多两位小数'
      }
      return ''
    }
    const missing = []
    if (!form.name.trim()) missing.push('姓名')
    if (!form.student_id.trim()) missing.push('学号')
    if (!form.project_group.trim()) missing.push('项目组')
    if (!form.title.trim()) missing.push('事项/标题')
    const amount = Number(form.amount)
    if (!form.amount.trim() || !Number.isFinite(amount) || amount <= 0) {
      missing.push('正金额')
    }
    if (!form.expense_date) missing.push('费用日期')
    if (missing.length) return `提交前请填写：${missing.join('、')}`
    const present = new Set([...attachments.value, ...pending.value].map(a => a.kind))
    const missingFiles = requiredKinds.value.filter(kind => !present.has(kind))
    return missingFiles.length
      ? `提交前请上传：${missingFiles.map(kind => ATTACHMENT_LABELS[kind]).join('、')}（各至少一份）`
      : ''
  }

  function onFileInputChange(event) {
    const files = Array.from(event?.target?.files || [])
    addFiles(files)
    if (event?.target) event.target.value = ''
  }

  /** Accumulate files selected in one or several picker sessions. */
  function addFiles(files) {
    if (busy.value) {
      toast('正在保存或上传，请稍候', 'error')
      return
    }
    const list = Array.from(files || []).filter(Boolean)
    if (!list.length) return
    const errors = []
    let added = 0
    for (const file of list) {
      const existingCount = attachments.value.length + pending.value.length
      const error = fileValidationError(file, limits.value, existingCount, uploadKind.value)
      if (error) {
        errors.push(error)
        continue
      }
      pending.value.push(createQueueItem(file, uploadKind.value))
      added += 1
    }
    selectionError.value = [...new Set(errors)].join('；')
    if (added) {
      uploadNotice.value = `已加入 ${added} 个文件；可继续选择，或直接保存/提交。`
    } else if (!selectionError.value) {
      toast('请选择要上传的 PDF、JPEG、PNG 或 WebP 文件', 'error')
    }
  }

  function pendingStatus(item) {
    if (item.status === 'uploading') return '上传中…'
    if (item.status === 'failed') return '上传失败，可重试'
    return '待上传'
  }

  function removePending(item) {
    if (busy.value) return
    const index = pending.value.indexOf(item)
    if (index < 0) return
    releaseQueueItem(item)
    pending.value.splice(index, 1)
    if (!pending.value.length) uploadNotice.value = ''
  }

  function clearPending() {
    if (busy.value) return
    clearQueue()
    uploadNotice.value = ''
  }

  function previewPending(item) {
    if (!item?.previewUrl) return
    preview.value = {
      file_url: item.previewUrl,
      original_name: item.name,
      download_url: '',
      previewable: true,
    }
  }

  async function save(statusValue) {
    if (busy.value) return
    const clientError = clientValidation(statusValue)
    if (clientError) {
      errorMsg.value = clientError
      toast(clientError, 'error')
      return
    }

    const token = ++saveGeneration
    const controller = new AbortController()
    saveController = controller
    const targetStatus = statusValue === 'submitted' ? 'submitted' : 'draft'
    const queue = pending.value.slice()
    const hasPending = queue.length > 0
    let uploadedCount = 0
    let formSaved = false
    let failure = null

    saving.value = statusValue
    errorMsg.value = ''
    uploadNotice.value = ''
    selectionError.value = ''
    uploadState.active = hasPending
    uploadState.current = ''
    uploadState.done = 0
    uploadState.total = queue.length
    const isActive = () => token === saveGeneration
      && !controller.signal.aborted

    try {
      if (!record.value) {
        // A new record with pending files is always created as a draft first;
        // it becomes submitted only after every queued file has uploaded.
        const createStatus = hasPending ? 'draft' : targetStatus
        const data = await createReimbursement(
          payload(createStatus), { signal: controller.signal })
        if (!isActive()) return
        applyRecord(data.reimbursement)
        applyLimits(data.limits)
        formSaved = true
        // Reuse this id for the rest of the operation; never POST again.
        await router.replace({
          name: 'reimbursement-detail',
          params: { id: data.reimbursement.id },
        })
        if (!isActive()) return
      } else if (record.value.status !== 'submitted' || !hasPending) {
        // Drafts save before uploading; submitted edits with queued files save
        // after uploading so a category change can include its required file.
        const formStatus = record.value.status === 'submitted'
          ? 'submitted' : 'draft'
        const data = await updateReimbursement(
          record.value.id, payload(formStatus), { signal: controller.signal })
        if (!isActive()) return
        applyRecord(data.reimbursement)
        applyLimits(data.limits)
        formSaved = true
      }

      for (const item of queue) {
        if (!isActive()) return
        if (!item || item.status === 'uploaded') continue
        uploadState.current = item.name
        item.status = 'uploading'
        item.error = ''
        try {
          const formData = new FormData()
          formData.append('kind', item.kind)
          formData.append('file', item.file)
          const data = await uploadAttachment(
            record.value.id, formData, { signal: controller.signal })
          if (!isActive() || !record.value) return
          const attachment = data.attachment
          record.value.attachments = [
            ...(record.value.attachments || []), attachment]
          record.value.attachment_count = record.value.attachments.length
          // Successful files leave the queue, so a retry cannot re-upload them.
          const index = pending.value.indexOf(item)
          if (index >= 0) {
            releaseQueueItem(item)
            pending.value.splice(index, 1)
          }
          uploadedCount += 1
          uploadState.done = uploadedCount
        } catch (e) {
          if (!isActive()) return
          item.status = 'failed'
          item.error = e?.message || '附件上传失败'
          failure = item
          break
        }
      }

      if (!isActive()) return
      if (failure) {
        const savedPart = record.value?.status === 'submitted'
          ? '记录状态仍为已提交，本次表单修改尚未保存'
          : (formSaved ? '记录已保存为草稿' : '记录/表单未保存')
        errorMsg.value = `${savedPart}；已上传 ${uploadedCount} 个附件；`
          + `「${failure.name}」上传失败：${failure.error}。`
          + '失败和未上传的文件仍在待上传列表，可直接重试；'
          + '不会重复创建记录或重新上传已成功的文件。'
        toast('部分附件上传失败，请重试', 'error')
        return
      }

      if (targetStatus === 'submitted' && (record.value?.status !== 'submitted' || !formSaved)) {
        const data = await updateReimbursement(
          record.value.id, payload('submitted'), { signal: controller.signal })
        if (!isActive()) return
        applyRecord(data.reimbursement)
        applyLimits(data.limits)
      } else if (targetStatus === 'draft' && record.value?.status !== 'draft') {
        const data = await updateReimbursement(
          record.value.id, payload('draft'), { signal: controller.signal })
        if (!isActive()) return
        applyRecord(data.reimbursement)
        applyLimits(data.limits)
      }

      uploadState.current = ''
      if (targetStatus === 'submitted') {
        uploadNotice.value = uploadedCount
          ? `已提交，${uploadedCount} 个附件已上传`
          : '已提交'
        toast('已提交', 'success')
      } else {
        uploadNotice.value = uploadedCount
          ? `草稿已保存，${uploadedCount} 个附件已上传`
          : '草稿已保存'
        toast('草稿已保存', 'success')
      }
    } catch (e) {
      if (!isActive() || e?.name === 'AbortError') return
      const message = e?.message || '保存失败'
      if (formSaved && record.value) {
        errorMsg.value = `表单已保存（${record.value.status === 'submitted'
          ? '已提交' : '草稿'}）；`
          + `${uploadedCount ? `已上传 ${uploadedCount} 个附件；` : ''}`
          + `后续操作失败：${message}。待上传文件仍保留，可直接重试。`
      } else {
        errorMsg.value = `保存失败：${message}。待上传文件仍保留。`
      }
      toast(errorMsg.value, 'error')
    } finally {
      if (token === saveGeneration) {
        saving.value = ''
        uploadState.active = false
        if (saveController === controller) saveController = null
      }
    }
  }

  async function removeAttachment(attachment) {
    if (!canEdit.value || busy.value) return
    if (!window.confirm(
      `确定删除附件「${attachment.original_name}」？文件会从服务器删除，不可恢复。`)) return
    attachmentDeleting.value = attachment.id
    try {
      await deleteAttachment(record.value.id, attachment.id)
      record.value.attachments = attachments.value.filter(
        a => a.id !== attachment.id)
      record.value.attachment_count = record.value.attachments.length
      toast('附件已删除', 'success')
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      attachmentDeleting.value = ''
    }
  }

  async function removeRecord() {
    if (!record.value || !canEdit.value || busy.value) return
    const count = record.value.attachment_count || 0
    if (!window.confirm(
      `确定删除该报账记录？\n\n已关联的 ${count} 个附件文件也会被删除，操作不可恢复。`)) {
      return
    }
    deleting.value = true
    try {
      await deleteReimbursement(record.value.id)
      toast('报账记录已删除', 'success')
      router.push({ name: 'reimbursements' })
    } catch (e) {
      toast(e.message, 'error')
    } finally {
      deleting.value = false
    }
  }

  watch(
    [() => route.name, () => route.params.id],
    () => load(),
    { immediate: true },
  )

  onBeforeUnmount(() => {
    loadGeneration += 1
    saveGeneration += 1
    loadController?.abort()
    saveController?.abort()
    loadController = null
    saveController = null
    clearQueue()
    preview.value = null
  })

  return {
    user,
    record, loading, saving, notFound, errorMsg, uploadKind, pending,
    selectionError, uploadNotice, fileInput, preview, deleting,
    attachmentDeleting, limits, uploadState, form, categories,
    routeIsNew, isNew, busy, canEdit, isAdminViewer, status,
    attachments, invoices, payments, isTravel, attachmentGroups, fileAccept, ATTACHMENT_LABELS,
    load, save, onFileInputChange, addFiles, pendingStatus, removePending,
    clearPending, previewPending, removeAttachment, removeRecord,
  }
}
