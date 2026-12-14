<script setup lang="ts">
import { computed, onUnmounted, ref } from "vue";
import {
  LLM_PROVIDERS,
  detectProviderIdFromUrl,
  getProviderById,
} from "../lib/llmProviders";
import {
  DEFAULT_ENGINE_URL,
  DEFAULT_LLM_BASE_URL,
  DEFAULT_LLM_MODEL,
  useSettingsStore,
} from "../stores/settings";
import { useEngineStore } from "../stores/engine";

const settings = useSettingsStore();
const engine = useEngineStore();

const saved = ref(false);
const saveError = ref("");
const testingEngine = ref(false);
const engineTestResult = ref<string>("");
const fetchingModels = ref(false);
const testingLlm = ref(false);
const modelFetchMsg = ref<string>("");
const customModel = ref(false);
let savedTimer: ReturnType<typeof setTimeout> | null = null;

const cnProviders = LLM_PROVIDERS.filter((p) => p.region === "cn");
const intlProviders = LLM_PROVIDERS.filter((p) => p.region === "intl");
const localAndCustomProviders = LLM_PROVIDERS.filter(
  (p) => p.region === "local" || p.region === "custom",
);

const activeProvider = computed(() => getProviderById(settings.llmProviderId));

function onSelectProvider(e: Event) {
  const pid = (e.target as HTMLSelectElement).value;
  customModel.value = pid === "custom";
  modelFetchMsg.value = "";
  settings.selectProvider(pid);
}

function onBaseUrlInput() {
  settings.llmProviderId = detectProviderIdFromUrl(settings.llmBaseUrl);
}

function onPickModel(e: Event) {
  const picked = (e.target as HTMLSelectElement).value;
  if (picked === "__custom__") {
    customModel.value = true;
    return;
  }
  settings.llmModel = picked;
}

async function onSave() {
  saveError.value = "";
  try {
    await settings.save();
    saved.value = true;
    if (savedTimer) clearTimeout(savedTimer);
    savedTimer = setTimeout(() => {
      saved.value = false;
      savedTimer = null;
    }, 2000);
  } catch (err: any) {
    saveError.value = err?.message || "保存设置失败";
  }
}

function onResetEngine() {
  settings.engineUrl = DEFAULT_ENGINE_URL;
}

function onResetLlmBase() {
  settings.llmBaseUrl = activeProvider.value?.baseUrl || DEFAULT_LLM_BASE_URL;
}

function onResetLlmModel() {
  settings.llmModel = activeProvider.value?.defaultModel || DEFAULT_LLM_MODEL;
  customModel.value = false;
}

async function onFetchModels() {
  modelFetchMsg.value = "";
  fetchingModels.value = true;
  try {
    const list = await settings.fetchRemoteModels();
    modelFetchMsg.value = `✅ 已成功获取 ${list.length} 个官方模型（提示：模型列表不校验余额，建议点击右侧「⚡ 测试对话与额度」确认可用额度）`;
  } catch (err: any) {
    modelFetchMsg.value = `❌ ${err?.message || "获取模型失败"}`;
  } finally {
    fetchingModels.value = false;
  }
}

async function onTestLlm() {
  modelFetchMsg.value = "";
  testingLlm.value = true;
  try {
    const res = await settings.testLlmConnection(engine.baseUrl);
    modelFetchMsg.value = `✅ 对话与额度检测通过：模型 ${res.model} 可正常计费生成（响应耗时 ${res.latencyMs} ms）`;
  } catch (err: any) {
    modelFetchMsg.value = `❌ ${err?.message || "对话与额度测试失败"}`;
  } finally {
    testingLlm.value = false;
  }
}

async function onTestEngine() {
  engineTestResult.value = "";
  testingEngine.value = true;
  if (!settings.engineUrl || !settings.engineUrl.trim()) {
    try {
      await engine.start();
      engineTestResult.value = "✅ 本地独立计算引擎连接就绪！工程项目底稿与关系型数据库均存储于本机。";
    } catch (err: any) {
      engineTestResult.value = `❌ 本地引擎启动异常：${err?.message || err || "未检测到本地引擎"}`;
    } finally {
      testingEngine.value = false;
    }
    return;
  }
  try {
    await engine.connectRemote(settings.engineUrl);
    engineTestResult.value = "✅ 自定义引擎端点连接成功！服务正常就绪。";
  } catch {
    engineTestResult.value = "❌ 连接失败：请检查本机或内网引擎地址、端口与防火墙放行状态。";
  } finally {
    testingEngine.value = false;
  }
}

onUnmounted(() => {
  if (savedTimer) {
    clearTimeout(savedTimer);
    savedTimer = null;
  }
});
</script>

<template>
  <div class="settings-wrap">
    <h2>系统设置</h2>

    <div v-if="settings.secretDecryptWarning" class="decrypt-warn-banner" role="alert">
      🔑 {{ settings.secretDecryptWarning }}
    </div>

    <section class="group">
      <h3>核心引擎连接</h3>
      <div class="field">
        <label>计算引擎服务地址</label>
        <div class="row">
          <input
            v-model="settings.engineUrl"
            type="text"
            placeholder="默认留空（使用本机 127.0.0.1 本地计算引擎，项目底稿存储于本机）"
          />
          <button class="ghost" @click="onResetEngine">默认(本地)</button>
          <button class="ghost" :disabled="testingEngine" @click="onTestEngine">
            {{ testingEngine ? "测试中…" : "测试并连接" }}
          </button>
        </div>
        <p
          v-if="engineTestResult"
          class="field-hint"
          :class="{
            ok: engineTestResult.startsWith('✅'),
            err: engineTestResult.startsWith('❌'),
          }"
        >
          {{ engineTestResult }}
        </p>
        <p class="field-desc">
          💡 提示：默认留空为<strong>本地优先引擎模式</strong>（项目工程底稿与数据库存储于本机磁盘；推理接口可对接任意国内外模型平台或单位内网私有化模型网关）。
        </p>
      </div>
    </section>

    <section class="group">
      <h3>大模型服务商配置（开放 BYOK · 兼容 OpenAI / Anthropic / 本地私有化）</h3>

      <div class="field">
        <label for="llm-provider-select">模型服务商（快速预设，可随时自定义地址与模型）</label>
        <select
          id="llm-provider-select"
          :value="settings.llmProviderId"
          @change="onSelectProvider"
        >
          <optgroup label="国内主流大模型平台">
            <option v-for="p in cnProviders" :key="p.id" :value="p.id">{{ p.name }}</option>
          </optgroup>
          <optgroup label="国际主流大模型平台">
            <option v-for="p in intlProviders" :key="p.id" :value="p.id">{{ p.name }}</option>
          </optgroup>
          <optgroup label="本地私有化与自定义网关">
            <option v-for="p in localAndCustomProviders" :key="p.id" :value="p.id">
              {{ p.name }}
            </option>
          </optgroup>
        </select>
        <p v-if="activeProvider?.note" class="field-desc">💡 {{ activeProvider.note }}</p>
      </div>

      <div class="field">
        <label for="llm-api-key">
          API Key
          <span v-if="activeProvider && !activeProvider.requiresApiKey" class="opt-tag">（本地部署可留空）</span>
        </label>
        <input
          id="llm-api-key"
          v-model="settings.llmKey"
          type="password"
          :placeholder="activeProvider?.keyPlaceholder || 'sk-...'"
          autocomplete="off"
        />
        <p class="field-desc">
          🔒 密钥仅保存在本机并由 Windows DPAPI 当前用户凭据加密落盘，绝不上传至任何第三方服务器。
        </p>
      </div>

      <div class="field">
        <label for="llm-base-url">Base URL（支持 OpenAI 兼容或 Anthropic 原生协议）</label>
        <div class="row">
          <input
            id="llm-base-url"
            v-model="settings.llmBaseUrl"
            type="text"
            placeholder="https://api.openai.com/v1"
            @input="onBaseUrlInput"
          />
          <button class="ghost" @click="onResetLlmBase">恢复预设</button>
        </div>
      </div>

      <div class="field">
        <label>模型选择（支持一键拉取厂商最新模型列表，或切换「自定义」手输任意模型 ID）</label>
        <div class="row">
          <select v-if="!customModel" :value="settings.llmModel" @change="onPickModel">
            <option v-for="m in settings.availableModels" :key="m" :value="m">{{ m }}</option>
            <option
              v-if="settings.llmModel && !settings.availableModels.includes(settings.llmModel)"
              :value="settings.llmModel"
            >
              {{ settings.llmModel }}（当前值，自定义 ID）
            </option>
            <option value="__custom__">自定义模型 ID…</option>
          </select>
          <template v-else>
            <input
              v-model="settings.llmModel"
              type="text"
              placeholder="输入任意模型 ID（如 gpt-4.1 / qwen-max / ep-xxx）"
            />
            <button class="ghost" @click="customModel = false">选列表</button>
          </template>
          <button class="ghost" @click="onResetLlmModel">默认</button>
          <button class="ghost" :disabled="fetchingModels || testingLlm" @click="onFetchModels">
            {{ fetchingModels ? "拉取中…" : "🔄 获取最新模型" }}
          </button>
          <button class="ghost" :disabled="testingLlm || fetchingModels" @click="onTestLlm">
            {{ testingLlm ? "检测中…" : "⚡ 测试对话与额度" }}
          </button>
        </div>
        <p
          v-if="modelFetchMsg"
          class="field-hint"
          :class="{
            ok: modelFetchMsg.startsWith('✅'),
            err: modelFetchMsg.startsWith('❌'),
          }"
        >
          {{ modelFetchMsg }}
        </p>
      </div>
    </section>

    <section class="group">
      <h3>隐私与检索边界</h3>
      <label class="toggle-row">
        <input v-model="settings.includeWebSearch" type="checkbox" />
        <span>
          <strong>允许写作时启用外部公开政策联网检索</strong>
          <small class="toggle-desc">
            默认关闭（纯本地双源 RAG，工程项目信息零外发）。开启后写作时会自动对企业名与内部编号脱敏后再检索公开政务政策。
          </small>
        </span>
      </label>
    </section>

    <div class="actions">
      <button class="primary" @click="onSave">保存设置</button>
      <span v-if="saved" class="saved">已保存</span>
      <span v-if="saveError" class="field-hint err">{{ saveError }}</span>
    </div>
  </div>
</template>

<style scoped>
.settings-wrap {
  max-width: 640px;
  margin: 0 auto;
  padding: 24px;
}
h2 {
  margin: 0 0 20px;
}
.decrypt-warn-banner {
  margin-bottom: 16px;
  padding: 12px 14px;
  border-radius: 8px;
  background: #fffbeb;
  border: 1px solid #fcd34d;
  color: #92400e;
  font-size: 13px;
  line-height: 1.5;
}
.group {
  margin-bottom: 24px;
  padding: 16px;
  background: #fff;
  border-radius: 10px;
  box-shadow: 0 1px 6px rgba(0, 0, 0, 0.05);
}
.group h3 {
  margin: 0 0 14px;
  font-size: 15px;
  color: #333;
}
.field {
  margin-bottom: 14px;
}
.field label {
  display: block;
  font-size: 13px;
  color: #555;
  margin-bottom: 4px;
}
.opt-tag {
  color: #0284c7;
  font-weight: 500;
}
.field input,
.field select {
  width: 100%;
  padding: 8px 10px;
  border: 1px solid #ddd;
  border-radius: 6px;
  box-sizing: border-box;
  font-size: 14px;
  background: #fff;
}
.row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.row input,
.row select {
  flex: 1;
  min-width: 180px;
}
.ghost {
  padding: 8px 12px;
  border: 1px solid #ddd;
  border-radius: 6px;
  background: #fff;
  cursor: pointer;
}
.toggle-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  font-size: 13px;
  color: #1e293b;
  cursor: pointer;
}
.toggle-row input[type="checkbox"] {
  margin-top: 3px;
  width: 16px;
  height: 16px;
}
.toggle-desc {
  display: block;
  margin-top: 4px;
  font-size: 12px;
  color: #64748b;
  line-height: 1.4;
}
.actions {
  display: flex;
  align-items: center;
  gap: 12px;
}
.primary {
  padding: 10px 24px;
  border: none;
  border-radius: 6px;
  background: #2b6cff;
  color: #fff;
  cursor: pointer;
}
.saved {
  color: #2a9;
  font-size: 13px;
}
.field-hint {
  margin: 6px 0 0;
  font-size: 12px;
  font-weight: 500;
}
.field-hint.ok {
  color: #16a34a;
}
.field-hint.err {
  color: #dc2626;
}
.field-desc {
  margin: 6px 0 0;
  font-size: 12px;
  color: #64748b;
  line-height: 1.4;
}
</style>
