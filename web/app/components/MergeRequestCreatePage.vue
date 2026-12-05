<script setup lang="ts">
import type { MergeRequest } from '~/types/merge_requests'
import type { CommitInfo, DiffStat, FileChange, RefsResponse } from '~/types/repository'

const props = defineProps<{
  projectId: string
  projectPath: string
  projectName: string
  refs: RefsResponse | null
  defaultBranch: string
}>()
const emit = defineEmits<{ (event: 'created', mergeRequest: MergeRequest): void }>()
const { user } = useAuth()

type Member = { user: { id: string; username: string; name?: string } }
type CompareResponse = { files: FileChange[]; stats: DiffStat; commits: CommitInfo[]; commits_ahead: number; commits_behind: number }
const stage = ref<'branches' | 'details'>('branches')
const sourceProject = ref(props.projectId)
const targetProject = ref(props.projectId)
const branches = computed(() => props.refs?.branches ?? [])
const source = ref(branches.value.find(branch => branch.name !== props.defaultBranch)?.name ?? branches.value[0]?.name ?? '')
const target = ref(props.defaultBranch || branches.value[0]?.name || '')
const error = ref('')
const comparing = ref(false)
const submitting = ref(false)
watch(() => [props.refs, props.defaultBranch] as const, () => {
  const all = props.refs?.branches ?? []
  if (!all.some(branch => branch.name === source.value)) source.value = all.find(branch => branch.name !== props.defaultBranch)?.name ?? all[0]?.name ?? ''
  if (!all.some(branch => branch.name === target.value)) target.value = props.defaultBranch || all[0]?.name || ''
})
const compareResult = ref<CompareResponse | null>(null)
const commits = computed(() => compareResult.value?.commits ?? [])
const files = computed(() => compareResult.value?.files ?? [])
const stats = computed(() => compareResult.value?.stats ?? null)
const commitCount = computed(() => compareResult.value?.commits_ahead ?? commits.value.length)
const activeTab = ref<'commits' | 'changes'>('commits')
const diffMode = ref<'split' | 'unified'>('unified')
const fileMode = ref<'tree' | 'list'>('tree')
const wrapLines = ref(false)
const diffsExpanded = ref(true)
const filesPaneOpen = ref(true)
const fileSearch = ref('')
const visibleFiles = computed(() => {
  const needle = fileSearch.value.trim().toLocaleLowerCase()
  if (!needle) return files.value
  // A glob-like search supports examples such as "*.vue" and "src/*.go".
  const parts = needle.split('*').filter(Boolean)
  return files.value.filter(file => {
    const path = file.path.toLocaleLowerCase()
    if (!needle.includes('*')) return path.includes(needle)
    let cursor = 0
    for (const part of parts) {
      const found = path.indexOf(part, cursor)
      if (found < 0) return false
      cursor = found + part.length
    }
    return true
  })
})
const sourceCandidates = computed(() => branches.value.filter(branch => branch.name !== target.value))
const targetCandidates = computed(() => branches.value.filter(branch => branch.name !== source.value))

async function compareBranches() {
  error.value = ''
  if (!branches.value.length) { error.value = 'Нет доступных ветвей. Сначала отправьте ветвь в репозиторий.'; return }
  if (!source.value || !target.value || source.value === target.value) { error.value = 'Выберите две разные ветви для сравнения.'; return }
  comparing.value = true
  compareResult.value = null
  try {
    const response = await api.get<CompareResponse>('/projects/' + props.projectId + '/repository/compare', {
      from: target.value, to: source.value, three_dot: 'true',
    })
    compareResult.value = {
      files: response.files ?? [],
      stats: response.stats ?? { files_changed: 0, additions: 0, deletions: 0 },
      commits: response.commits ?? [],
      commits_ahead: response.commits_ahead ?? response.commits?.length ?? 0,
      commits_behind: response.commits_behind ?? 0,
    }
    if (compareResult.value.commits_ahead === 0 && compareResult.value.commits.length === 0) {
      error.value = 'У ветви-источника нет коммитов, которых не хватает целевой ветви.'
      compareResult.value = null
      return
    }
    if (!title.value.trim()) title.value = titlePlaceholder.value
    stage.value = 'details'
    activeTab.value = 'commits'
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'Ветви не удалось сравнить.'
  } finally { comparing.value = false }
}

const title = ref('')
const draft = ref(false)
const description = ref('')
const plainEditing = ref(false)
const descriptionEl = ref<HTMLTextAreaElement | null>(null)
const assigneeId = ref('')
const reviewerId = ref('')
const milestone = ref('')
const labelInput = ref('')
const labels = ref<string[]>([])
const removeSourceBranch = ref(true)
const pipelineRequired = ref(false)
const squash = ref(false)
const members = ref<Member[]>([])
const knownMilestones = ref<string[]>([])
const knownLabels = ref<string[]>([])
const titlePlaceholder = computed(() => source.value.split('/').pop()?.split(/[-_]/).filter(Boolean).map(word => word.charAt(0).toUpperCase() + word.slice(1)).join(' ') ?? '')
const currentUserId = computed(() => user.value?.id ?? '')

async function loadFormOptions() {
  try {
    const response = await api.get<{ members: Member[] }>('/projects/' + props.projectId + '/members')
    members.value = response.members ?? []
  } catch { members.value = [] }
  if (user.value?.id && !members.value.some(member => member.user.id === user.value?.id)) {
    members.value.unshift({ user: { id: user.value.id, username: user.value.username, name: user.value.name ?? '' } })
  }
  try {
    const response = await api.get<{ merge_requests: MergeRequest[] }>('/projects/' + props.projectId + '/merge_requests', { state: 'all', limit: 100 })
    const existing = response.merge_requests ?? []
    knownMilestones.value = [...new Set(existing.map(mr => mr.milestone).filter((value): value is string => Boolean(value)))]
    knownLabels.value = [...new Set(existing.flatMap(mr => mr.labels ?? []))]
  } catch { /* Option lists may be empty on a new project. */ }
}
onMounted(() => void loadFormOptions())

function addLabels() {
  const next = labelInput.value.split(',').map(value => value.trim()).filter(Boolean)
  labels.value = [...new Set([...labels.value, ...next])]
  labelInput.value = ''
}
function removeLabel(label: string) { labels.value = labels.value.filter(value => value !== label) }
function handleLabelKey(event: KeyboardEvent) {
  if (event.key === 'Enter' || event.key === ',') { event.preventDefault(); addLabels() }
}
function insertMarkdown(before: string, after = before) {
  const el = descriptionEl.value
  const start = el?.selectionStart ?? description.value.length
  const end = el?.selectionEnd ?? start
  const selected = description.value.slice(start, end)
  const inserted = before + selected + after
  description.value = description.value.slice(0, start) + inserted + description.value.slice(end)
  nextTick(() => {
    if (!el) return
    el.focus()
    const selectionStart = start + before.length
    const selectionEnd = selected ? selectionStart + selected.length : selectionStart
    el.setSelectionRange(selectionStart, selectionEnd)
  })
}
function prefixMarkdownLine(prefix: string) {
  const el = descriptionEl.value
  const cursor = el?.selectionStart ?? description.value.length
  const lineStart = description.value.lastIndexOf('\n', cursor - 1) + 1
  description.value = description.value.slice(0, lineStart) + prefix + description.value.slice(lineStart)
  nextTick(() => {
    if (!el) return
    el.focus()
    el.setSelectionRange(cursor + prefix.length, cursor + prefix.length)
  })
}
function insertLink() { insertMarkdown('[текст ссылки](', ')') }
function formatDate(value?: string) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' }).format(date)
}
function shortSha(commit: CommitInfo) { return commit.short_sha || commit.sha.slice(0, 8) }
function fileId(index: number) { return 'mr-preview-diff-' + index }
function jumpToFile(index: number) { document.getElementById(fileId(index))?.scrollIntoView({ behavior: 'smooth', block: 'start' }) }
const jumpIndex = ref(0)
function jumpToDiff(direction: number) {
  const list = visibleFiles.value
  if (!list.length) return
  jumpIndex.value = (jumpIndex.value + direction + list.length) % list.length
  jumpToFile(files.value.indexOf(list[jumpIndex.value]))
}

async function submit() {
  error.value = ''
  if (!source.value || !target.value || source.value === target.value) { error.value = 'Выберите разные ветвь-источник и целевую ветвь.'; stage.value = 'branches'; return }
  const requestTitle = title.value.trim()
  if (!requestTitle) { error.value = 'Заголовок обязателен.'; return }
  submitting.value = true
  try {
    const response = await api.post<{ merge_request: MergeRequest; existing?: boolean }>('/projects/' + props.projectId + '/merge_requests', {
      source_branch: source.value,
      target_branch: target.value,
      title: requestTitle,
      description: description.value,
      squash: squash.value,
      is_draft: draft.value,
      assignee_id: assigneeId.value || null,
      reviewer_id: reviewerId.value || null,
      milestone: milestone.value.trim(),
      labels: labels.value,
      remove_source_branch: removeSourceBranch.value,
      pipeline_required: pipelineRequired.value,
    })
    emit('created', response.merge_request)
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'Запрос на слияние не удалось создать.'
  } finally { submitting.value = false }
}
</script>

<template>
  <div class="mr-create-page">
    <nav class="mr-create-breadcrumb" aria-label="Хлебные крошки">
      <NuxtLink to="/projects">Проекты</NuxtLink><span aria-hidden="true">/</span>
      <NuxtLink :to="'/p/' + projectPath">{{ projectName }}</NuxtLink><span aria-hidden="true">/</span>
      <NuxtLink :to="'/p/' + projectPath + '/-/merge_requests'">Запросы на слияние</NuxtLink><span aria-hidden="true">/</span>
      <strong>Новый запрос на слияние</strong>
    </nav>

    <section v-if="stage === 'branches'" class="mr-create-stage">
      <h1>Новый запрос на слияние</h1>
      <p class="mr-page-intro">Выберите ветвь-источник и целевую ветвь, чтобы сравнить ваши изменения.</p>
      <div class="mr-branch-select-grid">
        <section class="mr-branch-select-card">
          <div class="mr-field-heading"><span class="mr-branch-avatar">↗</span><div><h2>Ветвь-источник</h2><p>Ветвь с вашими изменениями</p></div></div>
          <label for="mr-create-source-project">Проект-источник</label>
          <select id="mr-create-source-project" v-model="sourceProject"><option :value="projectId">{{ projectName }} ({{ projectPath }})</option></select>
          <label for="mr-create-source-branch">Ветвь-источник</label>
          <select id="mr-create-source-branch" v-model="source" required>
            <option value="" disabled>Выберите ветвь-источник</option>
            <option v-for="branch in sourceCandidates" :key="branch.name" :value="branch.name">{{ branch.name }}</option>
          </select>
          <div class="mr-selected-branch"><span class="mr-source-dot"></span><span>{{ source || 'Выберите ветвь-источник' }}</span></div>
        </section>
        <div class="mr-branch-select-direction" aria-hidden="true">→</div>
        <section class="mr-branch-select-card">
          <div class="mr-field-heading"><span class="mr-branch-avatar target">↙</span><div><h2>Целевая ветвь</h2><p>Ветвь, которая получит изменения</p></div></div>
          <label for="mr-create-target-project">Целевой проект</label>
          <select id="mr-create-target-project" v-model="targetProject"><option :value="projectId">{{ projectName }} ({{ projectPath }})</option></select>
          <label for="mr-create-target-branch">Целевая ветвь</label>
          <select id="mr-create-target-branch" v-model="target" required>
            <option v-for="branch in targetCandidates" :key="branch.name" :value="branch.name">{{ branch.name }}</option>
          </select>
          <div class="mr-selected-branch"><span class="mr-target-dot"></span><span>{{ target || 'Выберите целевую ветвь' }}</span><span v-if="target === defaultBranch" class="mr-default-tag">По умолчанию</span></div>
        </section>
      </div>
      <div v-if="error" class="mr-inline-error" role="alert">{{ error }}</div>
      <div v-if="!branches.length" class="mr-inline-notice">Доступных ветвей пока нет. Отправьте хотя бы одну ветвь перед созданием запроса на слияние.</div>
      <div v-else-if="branches.length < 2" class="mr-inline-notice">Для создания запроса на слияние нужно минимум две ветви.</div>
      <div class="mr-compare-actions">
        <NuxtLink class="btn" :to="'/p/' + projectPath + '/-/merge_requests'">Отмена</NuxtLink>
        <button class="btn btn-primary" type="button" :disabled="comparing || branches.length < 2 || !source || !target || source === target" @click="compareBranches">
          {{ comparing ? 'Сравнение ветвей…' : 'Сравнить ветви и продолжить' }}
        </button>
      </div>
    </section>

    <section v-else class="mr-create-stage mr-details-stage">
      <h1>Новый запрос на слияние</h1>
      <p class="mr-branch-summary">Из <code>{{ source }}</code> в <code>{{ target }}</code>
        <button class="mr-text-button" type="button" @click="stage = 'branches'">Изменить ветви</button>
      </p>

      <form class="mr-create-form" @submit.prevent="submit">
        <div class="mr-main-fields">
          <div class="mr-field">
            <label for="mr-title">Заголовок <span class="required">*</span></label>
            <input id="mr-title" v-model="title" :placeholder="titlePlaceholder || 'Опишите изменение'" maxlength="255" required>
          </div>
          <label class="mr-draft-option"><input v-model="draft" type="checkbox"><span>Отметить как черновик</span><small>Черновики нельзя слить, пока они не отмечены готовыми.</small></label>

          <div class="mr-field">
            <div class="mr-label-row"><label for="mr-description">Описание</label><button class="mr-text-button" type="button" @click="plainEditing = !plainEditing">{{ plainEditing ? 'Показать панель форматирования' : 'Перейти к редактированию обычным текстом' }}</button></div>
            <div class="mr-markdown-editor">
              <div v-if="!plainEditing" class="mr-markdown-toolbar" role="toolbar" aria-label="Форматирование описания">
                <button type="button" title="Полужирный" @click="insertMarkdown('**', '**')"><strong>B</strong></button>
                <button type="button" title="Курсив" @click="insertMarkdown('*', '*')"><em>I</em></button>
                <button type="button" title="Зачёркнутый" @click="insertMarkdown('~~', '~~')"><s>S</s></button>
                <span class="mr-toolbar-separator"></span>
                <button type="button" title="Маркированный список" @click="prefixMarkdownLine('- ')">☷</button>
                <button type="button" title="Нумерованный список" @click="prefixMarkdownLine('1. ')">1.</button>
                <button type="button" title="Список задач" @click="prefixMarkdownLine('- [ ] ')">☑</button>
                <span class="mr-toolbar-separator"></span>
                <button type="button" title="Код" @click="insertMarkdown(String.fromCharCode(96), String.fromCharCode(96))">‹›</button>
                <button type="button" title="Цитата" @click="prefixMarkdownLine('&gt; ')">❝</button>
                <button type="button" title="Вставить ссылку" @click="insertLink">↗</button>
                <button type="button" title="Вставить таблицу" @click="insertMarkdown('| Столбец | Столбец |' + '\n' + '| --- | --- |' + '\n' + '| Значение | Значение |', '')">▦</button>
                <button type="button" title="Горизонтальная линия" @click="insertMarkdown('\n---\n', '')">＋</button>
              </div>
              <textarea id="mr-description" ref="descriptionEl" v-model="description" rows="8" placeholder="Напишите описание, объясните изменение и добавьте заметки о тестировании для рецензентов."></textarea>
              <div class="mr-markdown-footer"><span>Поддерживается Markdown</span><span>⌘ Enter для отправки</span></div>
            </div>
            <p class="mr-field-help">Добавьте контекст, заметки о реализации и результаты тестов для рецензентов.</p>
          </div>

          <div class="mr-extra-grid">
            <div class="mr-field">
              <label for="mr-assignee">Исполнитель</label>
              <div class="mr-input-action-row">
                <select id="mr-assignee" v-model="assigneeId"><option value="">Не назначен</option><option v-for="member in members" :key="member.user.id" :value="member.user.id">{{ member.user.name || member.user.username }} (@{{ member.user.username }})</option></select>
                <button class="mr-text-button" type="button" :disabled="!currentUserId" @click="assigneeId = currentUserId">Назначить мне</button>
              </div>
            </div>
            <div class="mr-field">
              <label for="mr-reviewer">Рецензент</label>
              <select id="mr-reviewer" v-model="reviewerId"><option value="">Не назначен</option><option v-for="member in members" :key="member.user.id" :value="member.user.id">{{ member.user.name || member.user.username }} (@{{ member.user.username }})</option></select>
            </div>
            <div class="mr-field">
              <label for="mr-milestone">Этап</label>
              <input id="mr-milestone" v-model="milestone" list="mr-milestone-options" placeholder="Выберите этап или введите название">
              <datalist id="mr-milestone-options"><option v-for="option in knownMilestones" :key="option" :value="option"></option></datalist>
            </div>
            <div class="mr-field">
              <label for="mr-label-input">Метки</label>
              <div class="mr-label-input-row"><input id="mr-label-input" v-model="labelInput" list="mr-label-options" placeholder="Выберите или введите метку" @keydown="handleLabelKey"><button type="button" class="btn mr-add-label" @click="addLabels">Добавить</button></div>
              <datalist id="mr-label-options"><option v-for="option in knownLabels" :key="option" :value="option"></option></datalist>
              <div v-if="labels.length" class="mr-label-chips"><span v-for="label in labels" :key="label" class="mr-label-chip">{{ label }}<button type="button" :aria-label="'Удалить метку ' + label" @click="removeLabel(label)">×</button></span></div>
            </div>
          </div>

          <div class="mr-field mr-pipeline-field">
            <label for="mr-pipeline-policy">Слияние может начаться</label>
            <select id="mr-pipeline-policy" v-model="pipelineRequired"><option :value="false">В любое время</option><option :value="true">После успешного выполнения пайплайна ветви-источника</option></select>
            <p class="mr-field-help">Если требуется, действие слияния остаётся недоступным, пока не пройдёт последний пайплайн ветви-источника.</p>
          </div>

          <section class="mr-merge-options">
            <h2>Параметры слияния</h2>
            <label class="mr-option-row"><input v-model="removeSourceBranch" type="checkbox"><span><strong>Удалить ветвь-источник при принятии запроса на слияние.</strong><small>Удалить ветвь-источник после успешного слияния.</small></span></label>
            <label class="mr-option-row"><input v-model="squash" type="checkbox"><span><strong>Объединить коммиты при принятии запроса на слияние.</strong><small>Объединить коммиты ветви-источника в один коммит.</small></span></label>
          </section>
        </div>

        <div v-if="error" class="mr-inline-error" role="alert">{{ error }}</div>
        <footer class="mr-create-actions"><div class="mr-action-note">Изменения будут проверены перед слиянием.</div><div class="mrc-action-buttons">
          <NuxtLink class="btn" :to="'/p/' + projectPath + '/-/merge_requests'">Отмена</NuxtLink>
          <button class="btn btn-primary" type="submit" :disabled="submitting || !title.trim() || !compareResult">{{ submitting ? 'Создание…' : 'Создать запрос на слияние' }}</button>
        </div></footer>
      </form>

      <section class="mr-preview">
        <div class="mr-preview-tabs" role="tablist" aria-label="Предпросмотр запроса на слияние">
          <button type="button" role="tab" :aria-selected="activeTab === 'commits'" :class="{ active: activeTab === 'commits' }" @click="activeTab = 'commits'">Коммиты <span class="mr-tab-count">{{ commitCount }}</span></button>
          <button type="button" role="tab" :aria-selected="activeTab === 'changes'" :class="{ active: activeTab === 'changes' }" @click="activeTab = 'changes'">Изменения <span class="mr-tab-count">{{ stats?.files_changed ?? files.length }}</span></button>
        </div>
        <div v-if="activeTab === 'commits'" class="mr-commit-preview">
          <div class="mr-preview-summary">{{ commitCount }} {{ commitCount === 1 ? 'коммит' : 'коммитов' }} из <code>{{ source }}</code> в <code>{{ target }}</code></div>
          <div v-if="!commits.length" class="mr-preview-empty">Нет коммитов для показа.</div>
          <article v-for="commit in commits" :key="commit.sha" class="mr-preview-commit">
            <span class="mr-commit-avatar">{{ (commit.author_name || '?').slice(0, 1).toUpperCase() }}</span>
            <div class="mr-commit-message"><strong>{{ commit.subject || commit.message }}</strong><small>{{ commit.author_name }} — автор, {{ formatDate(commit.timestamp) }}</small></div>
            <code class="mr-commit-sha">{{ shortSha(commit) }}</code>
          </article>
        </div>
        <div v-else class="mr-changes-preview">
          <div class="mr-diff-summary">
            <div class="mr-diff-total"><strong>{{ stats?.files_changed ?? files.length }}</strong> файлов изменено <span class="mr-additions">+{{ stats?.additions ?? 0 }}</span> <span class="mr-deletions">−{{ stats?.deletions ?? 0 }}</span></div>
            <div class="mr-diff-actions"><button type="button" class="mr-icon-button" title="Предыдущий изменённый файл" @click="jumpToDiff(-1)">↑</button><button type="button" class="mr-icon-button" title="Следующий изменённый файл" @click="jumpToDiff(1)">↓</button><button type="button" class="mr-icon-button" :title="diffsExpanded ? 'Свернуть все различия' : 'Развернуть все различия'" @click="diffsExpanded = !diffsExpanded">{{ diffsExpanded ? '−' : '+' }}</button><button type="button" class="mr-icon-button" :aria-pressed="wrapLines" title="Перенос длинных строк" @click="wrapLines = !wrapLines">↩</button></div>
          </div>
          <div class="mr-diff-workspace">
            <aside v-if="filesPaneOpen" class="mr-files-pane">
              <div class="mr-files-heading"><strong>Файлы</strong><span class="mr-tab-count">{{ visibleFiles.length }}</span><div class="mr-fill"></div><button type="button" class="mr-icon-button" title="Скрыть список файлов" @click="filesPaneOpen = false">◧</button></div>
              <label class="mr-file-search"><span aria-hidden="true">⌕</span><input v-model="fileSearch" type="search" placeholder="Поиск (напр. *.vue)"></label>
              <div class="mr-file-view-modes">
                <button type="button" :class="{ active: fileMode === 'list' }" title="Список файлов" :aria-pressed="fileMode === 'list'" @click="fileMode = 'list'">☷</button>
                <button type="button" :class="{ active: fileMode === 'tree' }" title="Дерево" :aria-pressed="fileMode === 'tree'" @click="fileMode = 'tree'">
                  <svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="4" cy="3" r="1.5" /><circle cx="4" cy="13" r="1.5" /><circle cx="12" cy="5" r="1.5" /><path d="M4 4.5v7M4 8h3a5 5 0 0 0 5-5" /></svg>
                </button>
              </div>
              <div v-if="!visibleFiles.length" class="mr-no-files">Нет файлов, соответствующих этому поиску.</div>
              <button v-for="change in visibleFiles" :key="change.path" type="button" class="mr-file-row" :style="{ paddingLeft: fileMode === 'tree' ? (change.path.split('/').length - 1) * 12 + 9 + 'px' : '9px' }" @click="jumpToFile(files.indexOf(change))">
                <span class="mr-file-status" :class="'status-' + change.status">{{ change.status === 'added' ? '+' : change.status === 'deleted' ? '−' : change.status === 'renamed' ? '↪' : '•' }}</span>
                <span class="mr-file-name">{{ change.path }}</span><span class="mr-file-stats"><i>+{{ change.additions }}</i><b>−{{ change.deletions }}</b></span>
              </button>
            </aside>
            <div v-else class="mr-files-collapsed"><button type="button" class="mr-icon-button" title="Показать список файлов" @click="filesPaneOpen = true">◧</button></div>
            <div class="mr-diff-content">
              <div class="mr-diff-toolbar"><div class="mr-fill"></div><button type="button" class="mr-diff-mode" :class="{ active: diffMode === 'split' }" :aria-pressed="diffMode === 'split'" @click="diffMode = 'split'">Раздельный</button><button type="button" class="mr-diff-mode" :class="{ active: diffMode === 'unified' }" :aria-pressed="diffMode === 'unified'" @click="diffMode = 'unified'">Совмещённый</button><button type="button" class="mr-icon-button" :aria-pressed="wrapLines" title="Перенос длинных строк" @click="wrapLines = !wrapLines">↩</button></div>
              <div v-if="!files.length" class="mr-preview-empty">Нет изменений для показа.</div>
              <div v-else-if="!diffsExpanded" class="mr-preview-empty">Все различия свёрнуты. Используйте кнопку разворота, чтобы показать их.</div>
              <div v-else class="mr-diff-file-list">
                <div v-for="change in visibleFiles" :id="fileId(files.indexOf(change))" :key="change.path" class="mr-preview-diff-file"><DiffFile :change="change" :view-mode="diffMode" :wrap-lines="wrapLines"><template #title><span class="mono">{{ change.path }}</span></template></DiffFile></div>
              </div>
            </div>
          </div>
        </div>
      </section>
    </section>
  </div>
</template>

