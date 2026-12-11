<script setup>
/**
 * 单个已保存附件的行。
 *
 * 独立组件而非内联 h() 子组件：模板/样式都在本组件内，scoped 的
 * `.attach-thumb` 等规则能真正命中元素；父组件的 scoped 样式不需要
 * 也无法穿透到子组件内部。缩略图固定 48px 且使用 contain，避免大图
 * 按自然尺寸撑破布局。
 */
import { formatBytes } from '../../../shared/format'

defineProps({
  attachment: { type: Object, required: true },
  busy: { type: Boolean, default: false },
  canEdit: { type: Boolean, default: false },
})

const emit = defineEmits(['preview', 'remove'])
</script>

<template>
  <div class="attach-line">
    <button v-if="attachment.previewable" type="button" class="attach-thumb-btn"
            :disabled="busy" :aria-label="`预览 ${attachment.original_name}`"
            @click="emit('preview', attachment)">
      <img class="attach-thumb" :src="attachment.file_url"
           :alt="attachment.original_name" loading="lazy">
    </button>
    <span v-else class="attach-icon" aria-hidden="true">文件</span>

    <div class="attach-meta">
      <div class="attach-name" :title="attachment.original_name">
        {{ attachment.original_name }}
      </div>
      <div class="attach-sub">
        {{ attachment.content_type }} · {{ formatBytes(attachment.size_bytes) }}
      </div>
    </div>

    <button v-if="attachment.previewable" type="button" class="btn btn-sm"
            :disabled="busy" @click="emit('preview', attachment)">预览</button>
    <a class="btn btn-sm" :href="attachment.download_url">下载</a>
    <button v-if="canEdit" type="button" class="btn btn-sm btn-danger"
            :disabled="busy" @click="emit('remove', attachment)">
      {{ busy ? '删除中…' : '删除' }}
    </button>
  </div>
</template>

<style scoped>
.attach-line {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  padding: 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface-2);
}
.attach-thumb-btn {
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
.attach-thumb-btn:disabled { cursor: default; opacity: .65; }
.attach-thumb {
  display: block;
  width: 48px;
  height: 48px;
  max-width: 48px;
  max-height: 48px;
  object-fit: contain;
  border-radius: 5px;
  background: var(--surface-3);
}
.attach-icon {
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
.attach-meta { flex: 1; min-width: 0; overflow: hidden; }
.attach-name {
  font-size: 12.5px;
  line-height: 1.35;
  overflow-wrap: anywhere;
  word-break: break-word;
  max-width: 100%;
}
.attach-sub {
  margin-top: 2px;
  color: var(--text-3);
  font-size: 11.5px;
  overflow-wrap: anywhere;
}
@media (max-width: 600px) {
  .attach-line { gap: 8px; padding: 7px; }
  .attach-line .btn { padding-inline: 8px; }
}
</style>
