<script setup lang="ts">
/**
 * Where this project deploys to, as its repository says so.
 *
 * Read-only, and deliberately a second copy of nothing. The rules live in the file,
 * because a rule about what reaches production is a claim about code and is reviewed
 * with it. What this shows is that same policy read back in words, because "which
 * branch reaches production" is a question people ask of the interface rather than of a
 * file they have to go and find.
 *
 * A page that let these be edited here would be a second answer to the same question,
 * and the two would disagree the moment either changed alone.
 */
interface Place {
  /** What this deployment is called — the entry's own name. */
  name: string
  /** Which module does the deploying. */
  module: string
  /** Which of that module's places it goes to, by the name the place is written under. */
  target: string
  tag_only: boolean
  rollout: boolean
  rules: string[]
}

const props = defineProps<{
  projectId: string
  branch: string
}>()

const places = ref<Place[]>([])
const loading = ref(true)
const error = ref('')

/** What a place listens for, in one sentence. */
function listensTo(place: Place): string {
  if (place.rules.length === 0) return 'каждый запуск'
  return place.rules.join(' · ')
}

onMounted(async () => {
  try {
    const answer = await api.get<{ places?: Place[] }>(
      `/projects/${props.projectId}/deploy-places`,
    )
    places.value = answer.places ?? []
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
  } finally {
    loading.value = false
  }
})
</script>

<template>
  <section class="places">
    <div class="places-block-head">
      <h3 class="block-title">Куда это развёртывается</h3>
      <span class="muted small">
        написано в .dogit-ci.yml ветки {{ props.branch }}, показано здесь для чтения
      </span>
    </div>

    <div v-if="loading" class="spinner">Загрузка…</div>
    <p v-else-if="error" class="muted small">{{ error }}</p>
    <p v-else-if="places.length === 0" class="muted small">
      Этот проект ничего не говорит о развёртывании куда-либо. Пайплайн, который
      собирает образ, — это пайплайн, который собирает.
    </p>

    <table v-else class="admin-table places-table">
      <thead>
        <tr>
          <th>Место</th>
          <th>Назначение</th>
          <th>Когда</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="place in places" :key="place.name || place.target">
          <td>
            <span class="place-name">{{ place.name || '—' }}</span>
            <!-- A place that only a tag can reach says so here rather than by its
                 absence: "every run" next to production would be the wrong thing to
                 read, and the rule is what stops it, not the prose. -->
            <span v-if="place.tag_only" class="badge badge-neutral">Только по тегу</span>
          </td>
          <!-- Who deploys it and where it goes: the module is the one doing the work,
               the place is the row of its own settings that says where in the cluster
               and with which credentials. -->
          <td class="small">
            <span class="mono">{{ place.module }}</span>
            <span class="muted"> → </span>
            <span class="mono">{{ place.target || '—' }}</span>
          </td>
          <td class="mono small">{{ listensTo(place) }}</td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

