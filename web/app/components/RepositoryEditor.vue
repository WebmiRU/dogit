<script setup lang="ts">
/**
 * File editor.
 *
 * Saving is a single request: the content becomes a blob, a tree and a commit on
 * the server, and the branch moves only if it has not moved since the file was
 * loaded. That is why the editor sends the blob id it started from — a conflict
 * is reported instead of silently overwriting someone else's work.
 */
import type { FileResponse, RefsResponse } from '~/types/repository'

const emit = defineEmits<{ (event: 'change-ref', ref: string): void }>()

const props = defineProps<{
  projectId: string
  projectPath: string
  refs: RefsResponse | null
  refName: string
  path: string
  canPush: boolean
}>()

const original = ref('')
const blobSha = ref('')
const loading = ref(true)
const loadError = ref('')
const saving = ref(false)
const saveError = ref('')
const conflict = ref('')

const content = ref('')
const message = ref('')
const targetBranch = ref('')
/** When set, the commit lands on a new branch instead of the one being viewed. */
const newBranch = ref('')

/** A new file has nothing to load; the path comes from the URL. */
const isNewFile = computed(() => props.path.endsWith('/-/new') || props.path === '')

onMounted(async () => {
  targetBranch.value = props.refName
  if (isNewFile.value) {
    loading.value = false
    message.value = `Добавить ${props.path}`
    return
  }
  await load()
})

watch(() => [props.refName, props.path], load)

async function load() {
  loading.value = true
  loadError.value = ''
  saveError.value = ''
  conflict.value = ''
  try {
    const file = await api.get<FileResponse>(`/projects/${props.projectId}/repository/file`, {
      ref: props.refName,
      path: props.path,
    })
    if (file.binary) {
      loadError.value = 'этот файл бинарный и не может быть изменён'
      return
    }
    original.value = file.content
    blobSha.value = file.sha
    content.value = file.content
    if (!message.value) message.value = `Изменить ${props.path}`
  } catch (caught) {
    // A file that is not there yet is not an error: it is a create.
    if (caught instanceof ApiError && caught.status === 404) {
      original.value = ''
      blobSha.value = ''
      content.value = ''
      if (!message.value) message.value = `Добавить ${props.path}`
      return
    }
    loadError.value = caught instanceof ApiError ? caught.message : 'ошибка запроса'
  } finally {
    loading.value = false
  }
}

const lineCount = computed(() => content.value.split('\n').length)

/** Tab indents instead of leaving the field, which is what an editor must do. */
function onTab(event: KeyboardEvent) {
  const el = event.target as HTMLTextAreaElement
  const start = el.selectionStart
  const end = el.selectionEnd

  event.preventDefault()
  content.value = `${content.value.slice(0, start)}  ${content.value.slice(end)}`
  nextTick(() => {
    el.selectionStart = el.selectionEnd = start + 2
  })
}

const dirty = computed(() => content.value !== original.value)

interface DiffLine {
  kind: ' ' | '+' | '-'
  text: string
}

/**
 * A line diff, computed in the browser so the preview needs no round trip.
 *
 * The common prefix and suffix are dropped first, which makes the usual case —
 * one file edited in a few places — cheap without needing a real diff algorithm.
 */
const diff = computed<DiffLine[]>(() => {
  const before = original.value.split('\n')
  const after = content.value.split('\n')

  let start = 0
  while (start < before.length && start < after.length && before[start] === after[start]) start++

  let end = 0
  while (
    end < before.length - start &&
    end < after.length - start &&
    before[before.length - 1 - end] === after[after.length - 1 - end]
  ) end++

  // The indexes are all within bounds of the array they index, but TypeScript
  // cannot see that, so each read is spelled out.
  const at = (lines: string[], index: number): string => lines[index] ?? ''

  const lines: DiffLine[] = []
  for (let i = 0; i < start; i++) lines.push({ kind: ' ', text: at(before, i) })
  for (let i = start; i < before.length - end; i++) lines.push({ kind: '-', text: at(before, i) })
  for (let i = start; i < after.length - end; i++) lines.push({ kind: '+', text: at(after, i) })
  for (let i = 0; i < end; i++) {
    lines.push({ kind: ' ', text: at(before, before.length - 1 - i) })
  }
  return lines
})

const changes = computed(() => ({
  additions: diff.value.filter((l) => l.kind === '+').length,
  deletions: diff.value.filter((l) => l.kind === '-').length,
}))

async function save() {
  saveError.value = ''
  conflict.value = ''
  saving.value = true
  try {
    const response = await api.post<{ commit_sha: string; branch: string }>(
      `/projects/${props.projectId}/repository/files`,
      {
        branch: targetBranch.value,
        new_branch: newBranch.value.trim(),
        path: props.path,
        content: content.value,
        message: message.value.trim(),
        start_sha: blobSha.value,
      },
    )
    await navigateTo(`/p/${props.projectPath}/-/commit/${response.commit_sha}`)
  } catch (caught) {
    if (caught instanceof ApiError && caught.status === 409) {
      conflict.value = caught.message
    } else {
      saveError.value = caught instanceof ApiError ? caught.message : 'ошибка запроса'
    }
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="card">
    <div class="toolbar">
      <BranchSelector v-if="!isNewFile" :refs="refs" :ref-name="refName" @change="emit('change-ref', $event)" />

      <div class="breadcrumbs">
        <NuxtLink :to="repoViewUrl(projectPath, 'tree', refName)">{{ projectPath }}</NuxtLink>
        <span class="sep">/</span>
        <span>{{ path }}</span>
      </div>

      <div class="spacer" />
      <NuxtLink
        v-if="!isNewFile"
        class="btn"
        :to="repoViewUrl(projectPath, 'blob', refName, path)"
      >
        Отмена
      </NuxtLink>
    </div>

    <div v-if="loading" class="spinner">Загрузка файла…</div>
    <div v-else-if="loadError" class="alert alert-error" style="margin: 16px">{{ loadError }}</div>

    <template v-else>
      <div v-if="!canPush" class="alert" style="margin: 16px">
        У вас есть доступ к этому проекту только на чтение, поэтому вы не можете делать сюда коммиты.
      </div>

      <div v-else class="editor-body">
        <div class="editor-area">
          <div class="gutter" aria-hidden="true">
            <span v-for="n in lineCount" :key="n">{{ n }}</span>
          </div>
          <textarea
            v-model="content"
            class="editor-input"
            spellcheck="false"
            autocomplete="off"
            autocapitalize="off"
            @keydown.tab="onTab"
          />
        </div>

        <details class="preview" :open="dirty">
          <summary>
            Изменения
            <span class="delta-add">+{{ changes.additions }}</span>
            <span class="delta-del">−{{ changes.deletions }}</span>
          </summary>
          <div class="diff">
            <div v-for="(line, index) in diff" :key="index" class="diff-line" :class="line.kind === '+' ? 'diff-add' : line.kind === '-' ? 'diff-del' : 'diff-ctx'">
              {{ line.text }}
            </div>
          </div>
        </details>

        <form class="commit-box" @submit.prevent="save">
          <div class="field">
            <label for="commit-branch">Коммит в</label>
            <select id="commit-branch" v-model="targetBranch" :disabled="!!newBranch.trim()">
              <option v-for="branch in refs?.branches ?? []" :key="branch.name" :value="branch.name">
                {{ branch.name }}
              </option>
            </select>
          </div>

          <div class="field">
            <label for="new-branch">или в новую ветвь</label>
            <input id="new-branch" v-model="newBranch" placeholder="оставьте пустым, чтобы сделать коммит в ветвь выше" />
          </div>

          <div class="field">
            <label for="commit-message">Сообщение коммита</label>
            <input id="commit-message" v-model="message" required />
          </div>

          <div v-if="conflict" class="alert alert-error">
            {{ conflict }}
            <div class="conflict-actions">
              <button class="btn" type="button" @click="load">Отменить мои изменения и перезагрузить</button>
            </div>
          </div>
          <div v-else-if="saveError" class="alert alert-error">{{ saveError }}</div>

          <button
            class="btn btn-primary"
            type="submit"
            :disabled="saving || !dirty || !message.trim()"
          >
            {{ saving ? 'Коммит…' : 'Закоммитить изменения' }}
          </button>
        </form>
      </div>
    </template>
  </div>
</template>

