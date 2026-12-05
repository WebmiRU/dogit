<script setup lang="ts">
/** SSH key management. */
import type { SSHKeySummary } from '~/types/dashboard'

const keys = ref<SSHKeySummary[]>([])
const loading = ref(true)
const loadError = ref('')

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const response = await api.get<{ keys: SSHKeySummary[] }>('/user/keys')
    keys.value = response.keys
  } catch (caught) {
    loadError.value = caught instanceof ApiError ? caught.message : 'ошибка запроса'
  } finally {
    loading.value = false
  }
}

onMounted(load)

const form = reactive({ title: '', key: '' })
const adding = ref(false)
const addError = ref('')

async function addKey() {
  addError.value = ''
  adding.value = true
  try {
    await api.post('/user/keys', { title: form.title, key: form.key })
    form.title = ''
    form.key = ''
    await load()
  } catch (caught) {
    addError.value = caught instanceof ApiError ? caught.message : 'ошибка запроса'
  } finally {
    adding.value = false
  }
}

async function removeKey(key: SSHKeySummary) {
  if (!confirm(`Удалить ${key.title || key.fingerprint}?`)) return
  try {
    await api.delete(`/user/keys/${key.id}`)
    keys.value = keys.value.filter((candidate) => candidate.id !== key.id)
  } catch (caught) {
    loadError.value = caught instanceof ApiError ? caught.message : 'ошибка запроса'
  }
}

/** Copies the public key command for platforms without a terminal. */
const sshDirHint = '~/.ssh/id_ed25519.pub'
</script>

<template>
  <div class="ssh-keys-page">
    <h1 class="page-title">SSH-ключи</h1>
    <p class="page-subtitle">
      Эти ключи аутентифицируют вас для git через SSH. Добавляйте только публичную
      половину — приватный ключ никогда не покидает ваш компьютер.
    </p>

    <div class="card" style="margin-bottom: 20px">
      <div class="card-header"><strong>Добавить ключ</strong></div>
      <div class="card-body">
        <div v-if="addError" class="alert alert-error">{{ addError }}</div>

        <form @submit.prevent="addKey">
          <div class="field">
            <label for="keyfile">Публичный ключ</label>
            <textarea
              id="keyfile"
              v-model="form.key"
              rows="4"
              :placeholder="`ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA... you@laptop`"
              required
            />
            <p class="muted" style="margin: 6px 0 0; font-size: 12px">
              Сгенерируйте его командой <code>ssh-keygen -t ed25519 -C "you@laptop"</code> и вставьте
              содержимое <code>{{ sshDirHint }}</code>.
            </p>
          </div>
          <div class="field">
            <label for="keytitle">Заголовок</label>
            <input id="keytitle" v-model="form.title" placeholder="laptop" />
          </div>
          <button class="btn btn-primary" type="submit" :disabled="adding">
            {{ adding ? 'Добавление…' : 'Добавить ключ' }}
          </button>
        </form>
      </div>
    </div>

    <div class="card">
      <div class="card-header"><strong>Зарегистрированные ключи</strong></div>

      <div v-if="loading" class="spinner">Загрузка ключей…</div>
      <div v-else-if="loadError" class="alert alert-error" style="margin: 16px">{{ loadError }}</div>
      <div v-else-if="keys.length === 0" class="feed-empty">
        Ключей ещё нет. Без ключа можно просматривать, но нельзя отправлять или клонировать.
      </div>
      <ul v-else class="tree-list">
        <li v-for="key in keys" :key="key.id">
          <span class="icon">🔑</span>
          <div class="name">
            <div>{{ key.title || 'без названия' }}</div>
            <div class="meta mono">{{ key.fingerprint }}</div>
          </div>
          <span class="meta">
            добавлен {{ timeAgo(key.created_at) }}
            <template v-if="key.last_used_at"> · использован {{ timeAgo(key.last_used_at) }}</template>
          </span>
          <button class="btn" type="button" @click="removeKey(key)">Удалить</button>
        </li>
      </ul>
    </div>

    <section class="card" style="margin-top: 20px">
      <div class="card-header"><strong>Клонирование с ключом</strong></div>
      <div class="card-body">
        <p class="muted" style="margin-top: 0">
          После добавления ключа настройте SSH-клиент на dogit и клонируйте. В
          разработке SSH-порт нестандартный, поэтому сначала добавьте
          запись хоста:
        </p>
        <pre class="code-sample">Host dogit
    HostName localhost
    Port 2222
    User git</pre>
        <pre class="code-sample">git clone git@dogit:group/project.git</pre>
      </div>
    </section>
  </div>
</template>

