<script setup lang="ts">
/**
 * The form for opening a merge request from the branches page.
 *
 * The source branch is chosen here rather than on the branch row because opening
 * one is a decision about a pair of branches, and the list of branches is also
 * where a person looks to find out what is there.
 */
import type { RefsResponse } from '~/types/repository'
import type { MergeRequest } from '~/types/merge_requests'

const props = defineProps<{
  projectId: string
  projectPath: string
  refs: RefsResponse | null
  defaultBranch: string
}>()

const emit = defineEmits<{ (event: 'created', mergeRequest: MergeRequest): void }>()

const open = ref(false)
const source = ref('')
const target = ref(props.defaultBranch)
const title = ref('')
const description = ref('')
const squash = ref(false)
const submitting = ref(false)
const error = ref('')

const branches = computed(() => props.refs?.branches ?? [])

// Only branches that are not the target can be the source, and the source must
// not be the default branch when something else is being merged into it.
const candidates = computed(() => branches.value.filter((b) => b.name !== target.value))

watch(open, (now) => {
  if (!now) return
  error.value = ''
  source.value = candidates.value[0]?.name ?? ''
  target.value = props.defaultBranch
  title.value = ''
})

/** A title is derived from the branch until the person writes their own. */
// The server derives a title from the branch name too; this is the same guess, so
// the field shows what will be used instead of leaving the person surprised.
const titlePlaceholder = computed(() => {
  const name = source.value.split('/').pop() ?? ''
  return name
    .split(/[-_]/)
    .filter(Boolean)
    .map((word) => {
      const first = word.charAt(0)
      return first.toUpperCase() + word.slice(1)
    })
    .join(' ')
})

async function submit() {
  error.value = ''
  submitting.value = true
  try {
    const response = await api.post<{ merge_request: MergeRequest }>(
      `/projects/${props.projectId}/merge_requests`,
      {
        source_branch: source.value,
        target_branch: target.value,
        title: title.value.trim(),
        description: description.value,
        squash: squash.value,
      },
    )
    emit('created', response.merge_request)
    open.value = false
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <section class="mr-create">
    <button class="btn btn-primary mr-open" type="button" @click="open = !open">
      <span class="mr-open-icon" aria-hidden="true">{{ open ? '×' : '+' }}</span>
      {{ open ? 'Отмена' : 'Новый запрос на слияние' }}
    </button>

    <div v-if="open" class="mr-panel">
      <header class="mr-heading">
        <nav class="mr-breadcrumb" aria-label="Хлебные крошки">
          <NuxtLink :to="`/p/${projectPath}/-/merge_requests`">Запросы на слияние</NuxtLink>
          <span aria-hidden="true">/</span>
          <span>Новый запрос на слияние</span>
        </nav>
        <div class="mr-heading-main">
          <div class="mr-heading-icon" aria-hidden="true">⇄</div>
          <div>
            <h2>Новый запрос на слияние</h2>
            <p>Сравните ветви и предложите свои изменения на рецензирование.</p>
          </div>
        </div>
      </header>

      <div v-if="error" class="alert alert-error mr-error" role="alert">
        <span class="mr-error-icon" aria-hidden="true">!</span>
        <div>
          <strong>Не удалось создать запрос на слияние</strong>
          <p>{{ error }}</p>
        </div>
      </div>

      <form class="mr-form" @submit.prevent="submit">
        <div class="mr-branch-grid">
          <section class="mr-branch-card">
            <div class="mr-branch-heading">
              <span class="mr-branch-symbol source" aria-hidden="true">↗</span>
              <div>
                <h3>Ветвь-источник</h3>
                <p>Изменения, которые вы хотите перенести</p>
              </div>
            </div>
            <label for="mr-source">Из</label>
            <select id="mr-source" v-model="source" required>
              <option value="" disabled>Выберите ветвь-источник</option>
              <option v-for="branch in candidates" :key="branch.name" :value="branch.name">
                {{ branch.name }}
              </option>
            </select>
            <div class="mr-branch-foot">
              <span class="mr-dot source-dot" />
              <span>{{ source || 'Выберите ветвь-источник' }}</span>
            </div>
          </section>

          <div class="mr-direction" aria-hidden="true">
            <span>→</span>
          </div>

          <section class="mr-branch-card target-card">
            <div class="mr-branch-heading">
              <span class="mr-branch-symbol target" aria-hidden="true">↙</span>
              <div>
                <h3>Целевая ветвь</h3>
                <p>Ветвь, которая получает изменения</p>
              </div>
            </div>
            <label for="mr-target">В</label>
            <select id="mr-target" v-model="target" required>
              <option v-for="branch in branches" :key="branch.name" :value="branch.name">
                {{ branch.name }}
              </option>
            </select>
            <div class="mr-branch-foot">
              <span class="mr-dot target-dot" />
              <span>{{ target || 'Выберите целевую ветвь' }}</span>
              <span v-if="target === props.defaultBranch" class="mr-default">По умолчанию</span>
            </div>
          </section>
        </div>

        <div v-if="!branches.length" class="mr-notice">
          Доступных ветвей пока нет. Отправьте ветвь в репозиторий перед созданием запроса на слияние.
        </div>
        <div v-else-if="!candidates.length" class="mr-notice">
          Для создания запроса на слияние нужны минимум две разные ветви.
        </div>

        <div class="mr-divider" />

        <div class="mr-details-layout">
          <section class="mr-details">
            <div class="mr-section-title">
              <h3>Детали запроса на слияние</h3>
              <p>Дайте рецензентам достаточно контекста, чтобы понять изменение.</p>
            </div>
            <div class="field">
              <label for="mr-title">Заголовок <span class="required">*</span></label>
              <input
                id="mr-title"
                v-model="title"
                :placeholder="titlePlaceholder || 'Опишите изменение'"
                maxlength="255"
                required
              />
              <p class="mr-hint">Короткое конкретное описание работает лучше всего.</p>
            </div>
            <div class="field">
              <label for="mr-description">Описание <span class="optional">Необязательно</span></label>
              <textarea
                id="mr-description"
                v-model="description"
                rows="8"
                placeholder="Что меняется и почему? Добавьте контекст или заметки о тестировании для рецензентов."
              />
            </div>
          </section>

          <aside class="mr-options">
            <div class="mr-section-title">
              <h3>Параметры слияния</h3>
              <p>Выберите, как будут записаны коммиты.</p>
            </div>
            <label class="mr-squash">
              <input v-model="squash" type="checkbox" />
              <span class="mr-check-custom" aria-hidden="true" />
              <span class="mr-squash-copy">
                <strong>Объединить коммиты</strong>
                <small>Объединить коммиты ветви-источника в один коммит при слиянии.</small>
              </span>
            </label>
          </aside>
        </div>

        <footer class="mr-actions">
          <div class="mr-action-note">
            <span class="mr-action-lock" aria-hidden="true">↳</span>
            Изменения будут проверены перед слиянием.
          </div>
          <div class="mr-action-buttons">
            <button class="btn" type="button" :disabled="submitting" @click="open = false">
              Отмена
            </button>
            <button
              class="btn btn-primary mr-submit"
              type="submit"
              :disabled="submitting || !source || !target || source === target || !branches.length"
            >
              <span v-if="!submitting" aria-hidden="true">＋</span>
              {{ submitting ? 'Создание…' : 'Создать запрос на слияние' }}
              <span v-if="!submitting" class="mr-submit-arrow" aria-hidden="true">→</span>
            </button>
          </div>
        </footer>
      </form>
    </div>
  </section>
</template>

