<script setup lang="ts">
/**
 * One registry, written down or edited.
 *
 * Both halves of the job in one component, because they are the same form with or without
 * a record behind it, and two copies of a form are two copies of a rule — and the rules
 * here are the ones that are easy to get wrong. A password field that is never given a
 * value must not blank the stored one; every switch is a switch, so editing a name must not
 * turn any of them off; and an empty address on an edit is a mistake to report rather than
 * a registry with nothing in it.
 *
 * So the form sends only what the reader changed, and says what an empty password means
 * instead of guessing: leaving it alone keeps the stored one, typing a new one replaces it,
 * and the button below it clears it on purpose.
 */
import type { DockerRegistryInput, WrittenDockerRegistry } from '~/types/registry'

const props = defineProps<{ registryId?: string }>()
const editing = computed(() => Boolean(props.registryId))

const { user } = useAuth()

const form = reactive({
  name: '',
  url: '',
  login: '',
  password: '',
  insecure_tls: false,
  note: '',
  enabled: true,
})

/**
 * Whether a record is still on its way.
 *
 * False to begin with, and true only for as long as a record is actually being fetched: a
 * form with nothing behind it has nothing to wait for, and a form that shows a spinner
 * until something arrives is a spinner that arrives for a form that was already there.
 */
const loading = ref(false)
const saving = ref(false)
const removing = ref(false)
const error = ref('')
const loaded = ref<WrittenDockerRegistry | undefined>()
/** Whether the reader has said they mean to remove the stored password. */
const clearPassword = ref(false)

onMounted(async () => {
  if (!user.value?.is_admin || !props.registryId) return
  loading.value = true
  try {
    const answer = await api.get<WrittenDockerRegistry>(`/registry/docker/${props.registryId}`)
    loaded.value = answer
    form.name = answer.name
    form.url = answer.url
    form.login = answer.login
    form.password = ''
    form.insecure_tls = answer.insecure_tls
    form.note = answer.note
    form.enabled = answer.enabled
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
  } finally {
    loading.value = false
  }
})

/**
 * What the form sends.
 *
 * The password only if the field says something about it, which is the one field that
 * cannot be treated as "whatever is in the box": an empty field nobody typed into is not
 * the same as an empty field they emptied on purpose, and only the second one may clear
 * what is stored. A new record starts with no password at all, so there an empty field
 * needs no saying.
 */
function payload(): DockerRegistryInput {
  const body: DockerRegistryInput = {
    name: form.name,
    url: form.url,
    login: form.login,
    insecure_tls: form.insecure_tls,
    note: form.note,
    enabled: form.enabled,
  }
  if (form.password !== '' || (editing.value && clearPassword.value)) {
    body.password = form.password
  }
  return body
}

/** The stored password is about to go, and the reader asked for it to. */
const removingPassword = computed(
  () => editing.value && clearPassword.value && form.password === '',
)

async function save() {
  if (saving.value) return
  saving.value = true
  error.value = ''
  try {
    const body = payload()
    if (editing.value && props.registryId) {
      await api.patch(`/registry/docker/${props.registryId}`, body)
    } else {
      await api.post('/registry/docker', body)
    }
    await navigateTo('/registry/docker')
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
  } finally {
    saving.value = false
  }
}

async function remove() {
  if (!props.registryId || removing.value) return
  // Named out loud, because this button is next to Save and beside Delete, and the three
  // of them do three different things to the same record.
  const reg = loaded.value
  const which = reg ? ` ${reg.name || reg.url}` : ' этот реестр'
  if (!confirm(`Удалить${which}? Это удаляет только саму запись — содержимое реестра не затрагивается.`)) {
    return
  }
  removing.value = true
  error.value = ''
  try {
    await api.delete(`/registry/docker/${props.registryId}`)
    await navigateTo('/registry/docker')
  } catch (caught) {
    error.value = caught instanceof ApiError ? caught.message : 'запрос не удался'
  } finally {
    removing.value = false
  }
}
</script>

<template>
  <div>
    <div class="repo-head">
      <div class="title">
        <h1 class="page-title" style="margin: 0">
          {{ editing ? 'Реестр' : 'Новый реестр' }}
        </h1>
        <p class="page-subtitle">
          <NuxtLink to="/registry/docker">Реестры</NuxtLink>
          <template v-if="editing"> · Docker</template>
        </p>
      </div>
      <button class="btn" type="button" @click="navigateTo('/registry/docker')">Назад</button>
    </div>

    <div v-if="!user?.is_admin" class="alert alert-info">
      Эта страница требует прав администратора.
    </div>

    <template v-else>
      <div v-if="error" class="alert alert-error">{{ error }}</div>
      <div v-if="loading" class="spinner">Загрузка…</div>

      <form v-else class="card registry-docker-form" @submit.prevent="save">
        <div class="card-body">
          <div class="field">
            <label for="url">Адрес</label>
            <input
              id="url"
              v-model="form.url"
              placeholder="registry.example.com:5000 или 192.168.1.103:8091"
              required
            />
            <p class="hint">
              Хост с портом, если он есть, и путь, если реестр обслуживается по пути.
              Разрешается ли имя, здесь не проверяется.
            </p>
          </div>

          <div class="field">
            <label for="name">Имя</label>
            <input id="name" v-model="form.name" placeholder="внутреннее зеркало" />
            <p class="hint">Для вас. Если поле пусто, в списке показывается адрес.</p>
          </div>

          <div class="field">
            <label for="login">Логин</label>
            <input id="login" v-model="form.login" autocomplete="off" />
          </div>

          <div class="field">
            <label for="password">Пароль</label>
            <input
              id="password"
              v-model="form.password"
              type="password"
              autocomplete="new-password"
              :placeholder="loaded?.has_password ? 'пароль задан' : 'нет'"
            />
            <p class="hint">
              <template v-if="loaded?.has_password">
                Хранится и здесь не показывается. Оставьте поле пустым, чтобы сохранить его.
              </template>
              <template v-else>Остаётся пустым, если реестру не нужны учётные данные.</template>
            </p>
            <label v-if="loaded?.has_password && !form.password" class="checkbox">
              <input v-model="clearPassword" type="checkbox" />
              Удалить сохранённый пароль при сохранении
            </label>
          </div>

          <div class="field">
            <label class="checkbox">
              <input v-model="form.insecure_tls" type="checkbox" />
              Не проверять сертификат (самоподписанный реестр)
            </label>
            <label class="checkbox">
              <input v-model="form.enabled" type="checkbox" />
              Используется
            </label>
          </div>

          <div class="field">
            <label for="note">Примечание</label>
            <textarea id="note" v-model="form.note" rows="2" />
          </div>

          <div v-if="removingPassword" class="alert alert-info">
            Сохранённый пароль будет удалён при сохранении.
          </div>

          <div class="docker-actions">
            <button class="btn btn-primary" type="submit" :disabled="saving">
              {{ saving ? 'Сохранение…' : editing ? 'Сохранить' : 'Добавить реестр' }}
            </button>
            <button
              v-if="editing"
              class="btn btn-danger"
              type="button"
              :disabled="removing"
              @click="remove"
            >
              {{ removing ? 'Удаление…' : 'Удалить' }}
            </button>
          </div>
        </div>
      </form>
    </template>
  </div>
</template>

