<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <section
      v-if="meta.key === 'sample_qc'"
      class="recheck-panel"
      data-testid="recheck-todo-panel"
    >
      <div class="recheck-head">
        <h3>复检待办列表（{{ recheckTodos.length }} 段）</h3>
        <button class="btn ghost" type="button" data-testid="refresh-recheck" @click="loadRecheckTodos">
          刷新复检待办
        </button>
      </div>
      <p v-if="!recheckTodos.length" data-testid="recheck-empty">暂无未关闭的复检待办</p>
      <ul v-else class="recheck-list">
        <li
          v-for="todo in recheckTodos"
          :key="String(todo.id)"
          class="recheck-item"
          :data-testid="`recheck-todo-${todo.id}`"
        >
          <div class="recheck-title">
            <strong>{{ todo.segment_id || todo.分段编号 || todo.id }}</strong>
            <span>{{ todo.version_id || '未定位版本' }}</span>
            <span>{{ todo.ms_range || todo.纠错范围毫秒 || '未定位时间' }}</span>
            <em>{{ todo.stage || todo.status }}</em>
          </div>
          <p class="recheck-body">{{ todo.excerpt || todo.original_text || todo.原文本 || '可沿定位回稿核对并复检' }}</p>
          <p v-if="todo.reason" class="block-reason">{{ todo.reason }}</p>
          <div class="todo-actions">
            <button
              class="btn primary"
              type="button"
              :data-testid="`pass-recheck-${todo.id}`"
              :disabled="todo.status === '已通过'"
              @click="passRecheckTodo(String(todo.id))"
            >
              该段复检通过
            </button>
          </div>
        </li>
      </ul>
    </section>

    <form class="filter-bar" @submit.prevent="applySearch">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <template v-if="meta.key === 'transcript_version'">
              <button
                v-if="row.发布申请编号"
                class="link"
                type="button"
                :data-testid="`open-reviewed-${row.id}`"
                @click="openReviewedContent(row)"
              >
                打开发布申请稿
              </button>
              <button
                class="link"
                type="button"
                :data-testid="`open-latest-${row.id}`"
                @click="openLatestContent(row)"
              >
                打开当前稿
              </button>
              <button
                v-if="row.发布申请编号 && row.原稿是否可发 !== '否'"
                class="link primary-link"
                type="button"
                :data-testid="`confirm-reviewed-${row.id}`"
                @click="confirmPublishChoice(row, 'reviewed')"
              >
                确认原已审稿发布
              </button>
              <button
                v-if="row.发布申请编号"
                class="link"
                type="button"
                :data-testid="`confirm-latest-${row.id}`"
                @click="confirmPublishChoice(row, 'latest')"
              >
                按当前新稿发布
              </button>
              <RouterLink
                class="link"
                :to="qcLink(row)"
                :data-testid="`go-qc-${row.id}`"
              >
                回抽样质检纠错/复检
              </RouterLink>
            </template>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input
            v-model="createValues[field]"
            :data-testid="`create-${field}`"
            :required="!meta.optionalFields?.includes(field)"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="contentModal" class="modal-backdrop" data-testid="content-modal" @click.self="contentModal = null">
      <section class="modal content-modal" role="dialog" aria-modal="true">
        <div class="content-head">
          <h3>{{ contentModal.title }}</h3>
          <button class="btn ghost" type="button" data-testid="close-content" @click="contentModal = null">关闭</button>
        </div>
        <pre class="content-body" data-testid="content-body">{{ contentModal.body }}</pre>
      </section>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="noticeMessage" class="success-text" data-testid="action-success">{{ noticeMessage }}</span>
      <span v-if="errorMessage" class="error-text" data-testid="action-error">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import {
  createEntry,
  downloadEntries,
  listEntries,
  runAction as applyAction,
  moduleMeta,
} from '@/api/backend-service'
import { fetchJson, request } from '@/api/client'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const route = useRoute()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const noticeMessage = ref('')
const recheckTodos = ref<EntryRow[]>([])
const contentModal = ref<{ title: string; body: string } | null>(null)
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
  void loadRecheckTodos()
}

async function applySearch() {
  await reload()
  await loadRecheckTodos()
}

async function loadRecheckTodos() {
  if (meta.key !== 'sample_qc') return
  try {
    const params = new URLSearchParams()
    if (filters.value.关联任务) params.set('task_id', filters.value.关联任务)
    if (filters.value.关联版本) params.set('version_id', filters.value.关联版本)
    if (filters.value.样本编号) params.set('sample_id', filters.value.样本编号)
    const query = params.toString()
    const payload = await fetchJson<{ items: EntryRow[] }>(`/api/recheck-todos${query ? `?${query}` : ''}`)
    recheckTodos.value = payload.items ?? []
  } catch {
    recheckTodos.value = []
  }
}

async function passRecheckTodo(todoId: string) {
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const response = await request(`/api/recheck-todos/${encodeURIComponent(todoId)}/pass`, {
      method: 'POST',
      body: JSON.stringify({ reviewer: 'editor' }),
    })
    const result = await response.json() as { ok: boolean; message: string }
    if (!result.ok) throw new Error(result.message)
    noticeMessage.value = result.message
    await loadRecheckTodos()
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '复检提交失败'
  }
}

function qcLink(row: EntryRow): { path: string; query: Record<string, string> } {
  const query: Record<string, string> = {}
  if (row.关联任务) query.关联任务 = String(row.关联任务)
  if (row.版本编号) query.关联版本 = String(row.版本编号)
  return { path: '/sample_qc', query }
}

function presentContent(title: string, item: EntryRow | undefined) {
  let body = '未找到可打开的正文快照'
  if (item) {
    if (typeof item.body === 'string' && item.body.trim()) body = item.body
    else if (typeof item.content === 'string' && item.content.trim()) body = item.content
    else if (Array.isArray(item.segments)) {
      body = item.segments.map((segment, index) => {
        const record = segment as Record<string, unknown>
        const position = record.ms_range || record.纠错范围毫秒 || record.segment_id || `段 ${index + 1}`
        const text = record.text || record.段内文本 || record.纠正文本 || ''
        return `[${String(position)}] ${String(text)}`
      }).join('\n')
    } else {
      body = JSON.stringify(item, null, 2)
    }
  }
  contentModal.value = { title, body }
}

async function openReviewedContent(row: EntryRow) {
  errorMessage.value = ''
  try {
    const requestId = row.发布申请编号 ? String(row.发布申请编号) : ''
    const url = requestId
      ? `/api/release/requests/${encodeURIComponent(requestId)}/reviewed-content`
      : `/api/transcript_version/${row.id}/content`
    const payload = await fetchJson<{ item?: EntryRow; message?: string }>(url)
    if (!payload.item) throw new Error(payload.message || '已复检稿不存在')
    presentContent(`发布申请所用已复检稿 · ${requestId || String(row.版本编号)}`, payload.item)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '稿件打开失败'
  }
}

async function openLatestContent(row: EntryRow) {
  errorMessage.value = ''
  try {
    const payload = await fetchJson<{ item?: EntryRow; message?: string }>(
      `/api/transcript_version/${row.id}/content`,
    )
    if (!payload.item) throw new Error(payload.message || '新稿不存在')
    presentContent(`当前最新稿 · ${String(row.版本编号)}`, payload.item)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '稿件打开失败'
  }
}

async function confirmPublishChoice(row: EntryRow, take: 'reviewed' | 'latest') {
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), '确认发布', {
      request_id: row.发布申请编号 ? String(row.发布申请编号) : undefined,
      take,
    })
    if (!result.ok) throw new Error(result.message)
    noticeMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '发布确认失败'
    await reload()
  }
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  noticeMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    noticeMessage.value = result.message
    await reload()
    await loadRecheckTodos()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
    await reload()
    await loadRecheckTodos()
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(async () => {
  for (const field of meta.fields) {
    const value = route.query[field]
    if (typeof value === 'string' && value.trim()) filters.value[field] = value
  }
  if (!filters.value.关联版本 && typeof route.query.version_id === 'string') {
    filters.value.关联版本 = route.query.version_id
  }
  await reload()
  await loadRecheckTodos()
})
</script>

<style scoped>
.success-text {
  color: #067647;
  max-width: 60%;
}

.recheck-panel {
  margin: 12px 0;
  padding: 14px 16px;
  border: 1px solid #fedf89;
  border-radius: 12px;
  background: #fffaeb;
}

.recheck-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.recheck-head h3 {
  margin: 0;
}

.recheck-list {
  display: grid;
  gap: 10px;
  margin: 12px 0 0;
  padding: 0;
  list-style: none;
}

.recheck-item {
  padding: 10px 12px;
  border: 1px solid #fec84b;
  border-radius: 10px;
  background: #fff;
}

.recheck-title {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  font-size: 13px;
}

.recheck-title em {
  color: #b54708;
  font-style: normal;
}

.recheck-body,
.block-reason {
  margin: 6px 0 0;
  font-size: 13px;
  line-height: 1.6;
}

.block-reason {
  color: #b42318;
}

.primary-link {
  font-weight: 700;
}

.content-modal {
  width: min(860px, 100%);
}

.content-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.content-body {
  margin: 12px 0 0;
  padding: 12px;
  max-height: 65vh;
  overflow: auto;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  background: #f8fafc;
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.7;
}

.row-actions {
  min-width: 260px;
}

.row-actions .link {
  margin-right: 10px;
  margin-bottom: 4px;
  white-space: nowrap;
}
</style>
