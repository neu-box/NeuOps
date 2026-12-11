<script setup>
/**
 * 报账详情/新建页面：只负责布局与模板。
 * 表单、加载、保存/提交、失败重试与上传队列控制在
 * ../composables/useReimbursementEditor.js；依赖由页面注入，便于真实 Vue
 * setup 测试继续控制 API/路由/提示。
 */
import { useRoute, useRouter } from 'vue-router'
import Icon from '../../../shared/ui/Icon.vue'
import Modal from '../../../shared/ui/Modal.vue'
import ReimbursementAttachmentRow from '../components/ReimbursementAttachmentRow.vue'
import { useReimbursementEditor } from '../composables/useReimbursementEditor'
import {
  getReimbursement, createReimbursement, updateReimbursement,
  uploadAttachment, deleteAttachment, deleteReimbursement,
} from '../api'
import { apiPath } from '../../../shared/api/http'
import { authRO, toast } from '../../../shared/store'
import { formatBytes, formatTime } from '../../../shared/format'
import {
  ACCEPT_ATTRIBUTE, WORD_ACCEPT_ATTRIBUTE, ATTACHMENT_LABELS,
  DEFAULT_LIMITS,
  createQueueItem,
  fileValidationError,
  normalizeLimits,
  releaseQueue,
  releaseQueueItem,
} from '../uploads'

const route = useRoute()
const router = useRouter()

const {
  record, loading, saving, notFound, errorMsg, uploadKind, pending,
  selectionError, uploadNotice, fileInput, preview, deleting,
  attachmentDeleting, limits, uploadState, form, categories, isNew,
  busy, canEdit, isAdminViewer, status, attachments, isTravel, attachmentGroups, fileAccept,
  load, save, onFileInputChange, addFiles, pendingStatus, removePending,
  clearPending,
  previewPending, removeAttachment, removeRecord,
} = useReimbursementEditor({
  route,
  router,
  toast,
  authRO,
  api: {
    getReimbursement, createReimbursement, updateReimbursement,
    uploadAttachment, deleteAttachment, deleteReimbursement,
  },
  uploads: {
    ACCEPT_ATTRIBUTE, WORD_ACCEPT_ATTRIBUTE, ATTACHMENT_LABELS,
    DEFAULT_LIMITS,
    createQueueItem,
    fileValidationError,
    normalizeLimits,
    releaseQueue,
    releaseQueueItem,
  },
})
</script>

<template>
  <div>
    <div class="page-head">
      <div>
        <h1 class="page-title">报账详情</h1>
        <div class="page-desc">
          {{ isNew ? '新建报账（可先选择多个附件，再一次性保存/提交）' : (record?.title || '加载中…') }}
        </div>
      </div>
      <div class="page-actions">
        <router-link class="btn btn-ghost" to="/reimbursements">← 返回列表</router-link>
      </div>
    </div>

    <div v-if="loading" class="card"><div class="empty-state"><p>加载中…</p></div></div>

    <div v-else-if="notFound" class="card">
      <div class="empty-state">
        <div class="icon">🔍</div>
        <p>报账记录不存在，或不属于当前用户</p>
      </div>
    </div>

    <template v-else>
      <div v-if="isAdminViewer" class="card notice-strip">
        <div class="card-body">
          管理员只读查看：可以查看全体记录，但只有记录本人可以修改或删除。
        </div>
      </div>

      <div v-if="errorMsg" class="card notice-strip danger">
        <div class="card-body">{{ errorMsg }}</div>
      </div>

      <div class="detail-grid mt-16">
        <div class="card">
          <div class="card-head">
            <span class="card-title">基本信息</span>
            <span class="grow" />
            <span v-if="record" class="badge"
                  :class="status === 'submitted' ? 'online' : 'offline'">
              <span class="dot" />{{ status === 'submitted' ? '已提交' : '草稿' }}
            </span>
            <span v-else class="badge offline"><span class="dot" />新建</span>
          </div>
          <div class="card-body">
            <div class="input-row">
              <div class="field grow">
                <label class="field-label">姓名 <span class="field-hint">提交时必填</span></label>
                <input v-model="form.name" class="input" maxlength="64"
                       :readonly="!canEdit" placeholder="报账人姓名">
              </div>
              <div class="field grow">
                <label class="field-label">学号 <span class="field-hint">提交时必填</span></label>
                <input v-model="form.student_id" class="input mono" maxlength="64"
                       :readonly="!canEdit" placeholder="报账人学号">
              </div>
              <div class="field grow">
                <label class="field-label">费用日期 <span class="field-hint">YYYY-MM-DD</span></label>
                <input v-model="form.expense_date" type="date" class="input"
                       :disabled="!canEdit">
              </div>
            </div>

            <div class="field">
              <label class="field-label">项目组 <span class="field-hint">提交时必填</span></label>
              <input v-model="form.project_group" class="input" maxlength="64"
                     :readonly="!canEdit" list="reimbursement-project-groups"
                     placeholder="如：agent组、infra组、db组">
              <datalist id="reimbursement-project-groups">
                <option value="agent组" />
                <option value="infra组" />
                <option value="db组" />
              </datalist>
            </div>

            <div class="field">
              <label class="field-label">事项 / 标题 <span class="field-hint">提交时必填</span></label>
              <input v-model="form.title" class="input" maxlength="200"
                     :readonly="!canEdit" placeholder="如：参加学术会议差旅">
            </div>

            <div class="input-row">
              <div class="field">
                <label class="field-label">金额 (CNY) <span class="field-hint">最多两位小数</span></label>
                <input v-model="form.amount" class="input mono" inputmode="decimal"
                       :readonly="!canEdit" placeholder="0.00">
              </div>
              <div class="field">
                <label class="field-label">类别</label>
                <input v-model="form.category" class="input" maxlength="64"
                       list="reimbursement-categories" :readonly="!canEdit"
                       placeholder="差旅 / 办公 / …">
                <datalist id="reimbursement-categories">
                  <option v-for="c in categories" :key="c" :value="c" />
                </datalist>
              </div>
              <div class="field">
                <label class="field-label">发票号 <span class="field-hint">可选</span></label>
                <input v-model="form.invoice_number" class="input mono" maxlength="128"
                       :readonly="!canEdit" placeholder="可选">
              </div>
            </div>

            <div class="field">
              <label class="field-label">备注</label>
              <textarea v-model="form.note" class="textarea" rows="4" maxlength="2000"
                        :readonly="!canEdit" placeholder="可选说明" />
            </div>

            <div v-if="canEdit" class="row wrap mt-8" style="gap:8px">
              <button v-if="!record || status === 'draft'" class="btn"
                      :disabled="busy" @click="save('draft')">
                {{ saving === 'draft' ? '保存中…'
                  : (pending.length ? `保存草稿并上传 (${pending.length})` : '保存草稿') }}
              </button>
              <button v-if="!record || status === 'draft'" class="btn btn-primary"
                      :disabled="busy" @click="save('submitted')">
                {{ saving === 'submitted' ? '提交中…'
                  : (pending.length ? `提交并上传 (${pending.length})` : '提交') }}
              </button>
              <button v-if="record && status === 'submitted'" class="btn btn-primary"
                      :disabled="busy" @click="save('submitted')">
                {{ saving === 'submitted' ? '保存中…'
                  : (pending.length ? `保存并上传 (${pending.length})` : '保存修改') }}
              </button>
              <span class="grow" />
              <button v-if="record" class="btn btn-danger" :disabled="busy"
                      @click="removeRecord">
                <Icon name="trash" :size="14" /> {{ deleting ? '删除中…' : '删除记录' }}
              </button>
            </div>
          </div>
        </div>

        <div class="card">
          <div class="card-head">
            <span class="card-title">记录信息</span>
          </div>
          <div class="card-body meta-grid">
            <template v-if="record">
              <span class="k">记录 ID</span><span class="v mono">{{ record.id }}</span>
              <span class="k">提交人</span><span class="v">{{ record.owner_username || '—' }}</span>
              <span class="k">创建时间</span><span class="v">{{ formatTime(record.created_at) }}</span>
              <span class="k">更新时间</span><span class="v">{{ formatTime(record.updated_at) }}</span>
              <span class="k">提交时间</span><span class="v">{{ record.submitted_at ? formatTime(record.submitted_at) : '—' }}</span>
              <span class="k">附件数</span><span class="v">{{ record.attachment_count }}</span>
            </template>
            <template v-else>
              <span class="k">状态</span><span class="v">尚未保存</span>
            </template>
            <span class="k">金额</span>
            <span class="v mono" style="font-size:15px;font-weight:600">¥{{ record?.amount || form.amount || '0.00' }}</span>
          </div>
        </div>
      </div>

      <div class="card mt-16">
        <div class="card-head">
          <span class="card-title">附件</span>
          <span class="card-sub">提交时必填；草稿可稍后补齐</span>
          <span class="grow" />
          <span class="text-3 small">
            最多 {{ limits.max_attachments }} 个，单个不超过
            {{ Math.max(1, Math.round(limits.max_file_bytes / 1024 / 1024)) }}MB
          </span>
        </div>
        <div class="card-body">
          <div v-if="!attachments.length && !pending.length" class="empty-state">
            <p class="text-3">
              请选择发票、支付凭证；差旅另需因公出差审批表，交通另需行程单。
            </p>
          </div>
          <div v-else class="attachment-groups">
            <div v-for="group in attachmentGroups" :key="group.kind">
              <div class="attach-title">
                {{ group.label }} ({{ group.items.length }})
                <span v-if="group.required" class="field-hint">必填</span>
              </div>
              <div v-for="a in group.items" :key="a.id" class="attach-row">
                <ReimbursementAttachmentRow
                  :attachment="a" :busy="attachmentDeleting === a.id"
                  :can-edit="canEdit" @preview="preview = a"
                  @remove="removeAttachment" />
              </div>
              <p v-if="!group.items.length" class="text-3 small">尚未上传</p>
            </div>
          </div>

          <div v-if="isTravel" class="travel-example mt-16">
            <div class="row wrap" style="gap:8px;align-items:center">
              <span class="attach-title" style="margin:0">因公出差审批表范例</span>
              <a class="btn btn-sm" :href="apiPath('/reimbursements/examples/travel-approval.doc')">下载 Word 范例</a>
            </div>
            <p class="text-3 small mt-8">图片是对应的注意事项和示例，红色的地方是需要进行修改的</p>
            <button type="button" class="example-thumb-btn" aria-label="放大审批表示例"
                    @click="preview = { previewable: true, file_url: apiPath('/reimbursements/examples/travel-approval.png'), original_name: '因公出差审批表范例' }">
              <img :src="apiPath('/reimbursements/examples/travel-approval.png')"
                   alt="因公出差审批表注意事项和示例，红色部分需修改" class="example-thumb" loading="lazy">
            </button>
          </div>

          <div v-if="canEdit" class="upload-box mt-16">
            <div class="input-row" style="align-items:end">
              <div class="field">
                <label class="field-label">新选择文件的默认类型</label>
                <select v-model="uploadKind" class="select" :disabled="busy">
                  <option v-for="(label, kind) in ATTACHMENT_LABELS" :key="kind" :value="kind">{{ label }}</option>
                </select>
              </div>
              <div class="field grow">
                <label class="field-label">
                  选择文件 <span class="field-hint">可多选；再次选择会累加</span>
                </label>
                <input ref="fileInput" type="file" class="input" multiple
                       :accept="fileAccept" :disabled="busy"
                       @change="onFileInputChange">
              </div>
            </div>

            <div v-if="pending.length" class="pending-box mt-8">
              <div class="row wrap" style="align-items:center;gap:8px">
                <span class="attach-title" style="margin:0">
                  待上传 ({{ pending.length }})
                </span>
                <span class="grow" />
                <button class="btn btn-sm" :disabled="busy" @click="clearPending">
                  清空待上传
                </button>
              </div>
              <div v-if="uploadState.active" class="upload-progress">
                正在上传 {{ Math.min(uploadState.done + 1, uploadState.total) }}
                / {{ uploadState.total }}：{{ uploadState.current || '准备中…' }}
              </div>
              <div v-for="item in pending" :key="item.key" class="pending-line">
                <button v-if="item.previewable" type="button" class="pending-thumb-btn"
                        :disabled="busy" :aria-label="`预览待上传 ${item.name}`"
                        @click="previewPending(item)">
                  <img class="pending-thumb" :src="item.previewUrl" :alt="item.name">
                </button>
                <span v-else class="pending-icon" aria-hidden="true">文件</span>
                <div class="pending-meta">
                  <div class="pending-name" :title="item.name">{{ item.name }}</div>
                  <div class="pending-sub">
                    {{ formatBytes(item.size) }} · {{ pendingStatus(item) }}
                  </div>
                  <div v-if="item.error" class="upload-notice error pending-error">
                    {{ item.error }}
                  </div>
                </div>
                <select v-model="item.kind" class="select pending-kind"
                        :disabled="busy" :aria-label="`${item.name} 的附件类型`">
                  <option v-for="(label, kind) in ATTACHMENT_LABELS" :key="kind" :value="kind">{{ label }}</option>
                </select>
                <button class="btn btn-sm btn-danger" :disabled="busy"
                        @click="removePending(item)">移除</button>
              </div>
            </div>

            <p v-if="selectionError" class="upload-notice error">{{ selectionError }}</p>
            <p v-if="uploadNotice" class="upload-notice success">{{ uploadNotice }}</p>
            <p class="text-3 small mt-8">
              支持多选 PDF 或图片，审批表另支持 Word。上传失败可直接重试。
            </p>
          </div>
        </div>
      </div>
    </template>

    <Modal :model-value="!!preview" title="附件预览" @close="preview = null">
      <div class="preview-wrap">
        <img v-if="preview?.previewable" :src="preview?.file_url"
             :alt="preview?.original_name" class="preview-img">
      </div>
      <div class="text-3 small mt-8">{{ preview?.original_name }}</div>
      <template #footer>
        <a v-if="preview?.download_url" class="btn" :href="preview.download_url">
          <Icon name="download" :size="14" /> 下载
        </a>
        <button class="btn" @click="preview = null">关闭</button>
      </template>
    </Modal>
  </div>
</template>

<style scoped>
.example-thumb-btn { display: block; padding: 0; border: 1px solid var(--border); background: transparent; cursor: zoom-in; border-radius: 6px; overflow: hidden; }
.example-thumb { display: block; width: 240px; max-width: 100%; height: 160px; object-fit: contain; }
.travel-example { padding-top: 14px; border-top: 1px solid var(--border); }
.detail-grid {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(260px, 1fr);
  gap: 16px;
  align-items: start;
}
.meta-grid {
  display: grid;
  grid-template-columns: 92px minmax(0, 1fr);
  gap: 8px 12px;
  font-size: 12.5px;
}
.meta-grid .k { color: var(--text-3); }
.meta-grid .v { overflow-wrap: anywhere; }
.notice-strip { border-color: var(--border); }
.notice-strip .card-body { padding: 10px 16px; font-size: 12.5px; }
.notice-strip.danger { border-color: var(--danger); color: var(--danger); }
.attachment-groups {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
}
.attach-title { font-weight: 600; font-size: 12.5px; margin-bottom: 8px; }
.attach-row { margin-bottom: 8px; }
.upload-box {
  padding-top: 14px;
  border-top: 1px solid var(--border);
}
.pending-box {
  padding: 10px;
  border: 1px dashed var(--border);
  border-radius: 8px;
  background: var(--surface-2);
}
.upload-progress {
  margin: 8px 0;
  padding: 7px 10px;
  border-radius: 6px;
  background: var(--surface-3);
  color: var(--text-2);
  font-size: 12.5px;
}
.pending-line {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  padding: 8px 0;
  border-top: 1px solid var(--border);
}
.pending-line:first-of-type { border-top: 0; }
.pending-thumb-btn {
  display: block;
  flex: none;
  width: 48px;
  height: 48px;
  padding: 0;
  overflow: hidden;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--surface-3);
  cursor: zoom-in;
}
.pending-thumb {
  display: block;
  width: 48px;
  height: 48px;
  max-width: 48px;
  max-height: 48px;
  object-fit: contain;
}
.pending-icon {
  display: grid;
  place-items: center;
  flex: none;
  width: 48px;
  height: 48px;
  border-radius: 6px;
  background: var(--surface-3);
  color: var(--text-3);
  font-size: 11px;
}
.pending-meta { flex: 1; min-width: 0; overflow: hidden; }
.pending-name {
  font-size: 12.5px;
  line-height: 1.35;
  overflow-wrap: anywhere;
  word-break: break-word;
}
.pending-sub { color: var(--text-3); font-size: 11.5px; }
.pending-kind { width: 104px; flex: none; }
.pending-error { margin-top: 4px !important; }
.upload-notice {
  margin: 8px 0 0;
  font-size: 12.5px;
  padding: 7px 10px;
  border-radius: 6px;
}
.upload-notice.success { color: var(--success); background: var(--success-soft, rgba(34,197,94,.1)); }
.upload-notice.error { color: var(--danger); background: var(--danger-soft, rgba(239,68,68,.1)); }
.preview-wrap {
  display: flex;
  justify-content: center;
  max-width: 100%;
  overflow: hidden;
}
.preview-img {
  display: block;
  width: auto;
  height: auto;
  max-width: 100%;
  max-height: 60vh;
  object-fit: contain;
}
@media (max-width: 900px) {
  .detail-grid, .attachment-groups { grid-template-columns: minmax(0, 1fr); }
  .pending-line { flex-wrap: wrap; }
  .pending-kind { width: 100%; }
  .preview-img { max-height: 50vh; }
}
</style>
