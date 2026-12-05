<script setup lang="ts">
/**
 * Conflict resolution for a merge request.
 *
 * git leaves three versions of a conflicted file and refuses to choose. This shows
 * them one after another, full width — code is wider than a third of a column —
 * and lets a person pick one by clicking it, or write something else.
 *
 * Nothing is written until the merge happens, so looking costs nothing.
 */
import type { MergeRequest } from '~/types/merge_requests'

const props = defineProps<{
  projectId: string
  projectPath: string
  mr: MergeRequest
}>()

const emit = defineEmits<{ (event: 'resolved'): void }>()

interface ConflictFile {
  path: string
  status: string
  base: string
  ours: string
  theirs: string
  base_text: string
  ours_text: string
  theirs_text: string
}

/** ours | theirs | base | manual */
type Choice = 'ours' | 'theirs' | 'base' | 'manual'

const files = ref<ConflictFile[]>([])
const loading = ref(true)
const error = ref('')
const choices = ref<Record<string, Choice>>({})
const manual = ref<Record<string, string>>({})
const resolving = ref(false)

async function load() {
  loading.value = true
  error.value = ''
  try {
    const response = await api.get<{ conflicts: ConflictFile[] }>(
      `/projects/${props.projectId}/merge_requests/${props.mr.iid}/conflicts`,
    )
    files.value = response.conflicts ?? []
    // The target branch's side is the default: it is the history this merge is
    // joining, so a person who wanted the other side has to say so deliberately.
    for (const file of files.value) choices.value[file.path] = 'ours'
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
  } finally {
    loading.value = false
  }
}

onMounted(load)
watch(() => props.mr.iid, load)

/** Which side is in the merge for this file right now. */
function pick(file: ConflictFile, choice: Choice) {
  choices.value[file.path] = choice
}

async function resolveAndMerge() {
  resolving.value = true
  error.value = ''
  try {
    const resolutions = files.value.map((file) => {
      const choice = choices.value[file.path] ?? 'ours'
      if (choice === 'manual') return { path: file.path, text: manual.value[file.path] ?? '' }
      return { path: file.path, stage: choice }
    })

    await api.post(`/projects/${props.projectId}/merge_requests/${props.mr.iid}/merge`, {
      method: 'merge',
      resolutions,
    })
    emit('resolved')
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
  } finally {
    resolving.value = false
  }
}

/**
 * The three versions, in the order they are offered.
 *
 * The names say what each one is rather than which side won: "theirs" is
 * meaningless to anyone who has not read a git manual.
 */
function versions(file: ConflictFile) {
  return [
    {
      key: 'ours' as Choice,
      title: `Целевая ветвь, ${props.mr.target_branch}`,
      note: 'Содержимое ветви, в которую выполняется слияние, на сегодняшний день. При выборе этого варианта целевая ветвь для данного файла остаётся без изменений.',
      text: file.ours_text,
      exists: !!file.ours,
    },
    {
      key: 'theirs' as Choice,
      title: `Ветвь-источник, ${props.mr.source_branch}`,
      note: 'Содержимое ветви, которая запрашивает слияние. При выборе этого варианта изменения этого файла переносятся.',
      text: file.theirs_text,
      exists: !!file.theirs,
    },
    {
      key: 'base' as Choice,
      title: 'До изменений с любой стороны',
      note: 'Файл в том виде, в каком он был там, где ветви разошлись. При выборе этого варианта оба изменения файла отбрасываются — обычно это значит, что этому файлу вообще не место в слиянии.',
      text: file.base_text,
      exists: !!file.base,
    },
  ]
}
</script>

<template>
  <div class="card">
    <div class="card-header"><strong>Разрешить конфликты</strong></div>

    <div class="card-body">
      <div v-if="loading" class="muted">Чтение конфликтующих файлов…</div>
      <div v-else-if="error" class="alert alert-error">{{ error }}</div>
      <div v-else-if="files.length === 0" class="muted">Разрешать нечего.</div>

      <template v-else>
        <p class="muted resolver-note">
          git оставил {{ files.length }} {{ files.length === 1 ? 'файл' : 'файла' }} с
          изменениями с обеих сторон и не сделал выбор. Выберите, что каждый файл должен
          содержать в результате, или напишите его сами. Ничего не коммитится, пока вы не
          сольёте.
        </p>

        <div v-for="file in files" :key="file.path" class="conflict">
          <div class="toolbar">
            <NuxtLink
              class="mono"
              :to="repoViewUrl(projectPath, 'blob', mr.target_branch, file.path)"
            >
              {{ file.path }}
            </NuxtLink>
            <span class="badge">{{ file.status }}</span>
            <div class="spacer" />
            <span class="choice-label">
              В результате:
              <strong>
                {{
                  choices[file.path] === 'manual'
                    ? 'написано вручную'
                    : choices[file.path] === 'ours'
                      ? `версия ${mr.target_branch}`
                      : choices[file.path] === 'theirs'
                        ? `версия ${mr.source_branch}`
                        : 'исходная версия'
                }}
              </strong>
            </span>
          </div>

          <button
            v-for="version in versions(file)"
            :key="version.key"
            class="version"
            type="button"
            :class="{ picked: choices[file.path] === version.key }"
            :disabled="!version.exists"
            @click="pick(file, version.key)"
          >
            <header>
              <span class="title">{{ version.title }}</span>
              <span v-if="choices[file.path] === version.key" class="marker">✓ в результате</span>
            </header>
            <p class="conflict-note">{{ version.note }}</p>
            <pre v-if="version.exists">{{ version.text }}</pre>
            <p v-else class="absent">На этой стороне этого файла вообще нет.</p>
          </button>

          <div class="field">
            <label class="write-label">
              <input
                type="checkbox"
                :checked="choices[file.path] === 'manual'"
                @change="pick(file, ($event.target as HTMLInputElement).checked ? 'manual' : 'ours')"
              />
              Написать результат самостоятельно
            </label>
            <textarea
              v-if="choices[file.path] === 'manual'"
              v-model="manual[file.path]"
              rows="10"
              spellcheck="false"
              :placeholder="`Содержимое, которое должно быть у ${file.path} после слияния`"
            />
          </div>
        </div>

        <button class="btn btn-primary" type="button" :disabled="resolving" @click="resolveAndMerge">
          {{ resolving ? 'Слияние…' : 'Слить с этими разрешениями' }}
        </button>
      </template>
    </div>
  </div>
</template>

