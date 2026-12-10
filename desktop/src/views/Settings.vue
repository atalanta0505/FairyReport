<script setup lang="ts">
import { ref } from "vue";
import { useSettingsStore, DEFAULT_ENGINE_URL, DEFAULT_LLM_BASE_URL, DEFAULT_LLM_MODEL } from "../stores/settings";
import { useEngineStore } from "../stores/engine";

const settings = useSettingsStore();
const engine = useEngineStore();

const saved = ref(false);
const testingEngine = ref(false);
const engineTestResult = ref<string>("");
const fetchingModels = ref(false);
const testingLlm = ref(false);
const modelFetchMsg = ref<string>("");
const customModel = ref(false);
const DEEPSEEK_GUIDE_URL = "https://api-docs.deepseek.com/zh-cn/";

async function onOpenApiKeyGuide() {
  try {
    if (typeof (globalThis as any).__TAURI_INTERNALS__ !== "undefined") {
      const { open } = await import("@tauri-apps/plugin-shell");
      await open(DEEPSEEK_GUIDE_URL);
      return;
    }
  } catch {
    /* 回退到浏览器打开 */
  }
  window.open(DEEPSEEK_GUIDE_URL, "_blank", "noopener,noreferrer");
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
  await settings.save();
  saved.value = true;
  setTimeout(() => (saved.value = false), 2000);
}

function onResetEngine() {
  settings.engineUrl = DEFAULT_ENGINE_URL;
}

function onResetLlmBase() {
  settings.llmBaseUrl = DEFAULT_LLM_BASE_URL;
}

function onResetLlmModel() {
  settings.llmModel = DEFAULT_LLM_MODEL;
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
      engineTestResult.value = "✅ 已启动本地独立计算引擎并成功就绪！工程底稿 100% 本地封闭。";
    } catch (err: any) {
      engineTestResult.value = `❌ 本地引擎启动异常：${err?.message || err || "未检测到本地引擎"}`;
    } finally {
      testingEngine.value = false;
    }
    return;
  }
  try {
    await engine.connectRemote(settings.engineUrl);
    engineTestResult.value = "✅ 云端引擎连接成功！服务正常就绪。";
  } catch {
    engineTestResult.value = "❌ 连接失败：请检查云服务器 IP、端口 8000 与防火墙放行状态。";
  } finally {
    testingEngine.value = false;
  }
}
</script>

<template>
  <div class="settings-wrap">
    <h2>系统设置</h2>

    <section class="group">
      <h3>核心引擎连接</h3>
      <div class="field">
        <label>计算引擎服务地址</label>
        <div class="row">
          <input
            v-model="settings.engineUrl"
            type="text"
            placeholder="默认留空（纯本地物理隔离引擎，资料 100% 不出机）"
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
            ok: engineTestResult.includes('成功') || engineTestResult.includes('就绪'),
            err: engineTestResult.includes('失败') || engineTestResult.includes('未检测'),
          }"
        >
          {{ engineTestResult }}
        </p>
        <p class="field-desc">
          💡 提示：默认留空为<strong>纯本地引擎模式</strong>（工程底稿 100% 封闭在本地电脑，物理级隔离，零上传）。
        </p>
      </div>
    </section>

    <section class="group">
      <h3>
        LLM 配置（<a
          :href="DEEPSEEK_GUIDE_URL"
          target="_blank"
          rel="noopener noreferrer"
          class="guide-link"
          @click.prevent="onOpenApiKeyGuide"
        >DeepSeek API-Key 官方申请指南</a>）
      </h3>
      <div class="field">
        <label>API Key</label>
        <input v-model="settings.llmKey" type="password" placeholder="sk-..." />
      </div>
      <div class="field">
        <label>Base URL (OpenAI 兼容)</label>
        <div class="row">
          <input v-model="settings.llmBaseUrl" type="text" placeholder="https://api.deepseek.com" />
          <button class="ghost" @click="onResetLlmBase">默认</button>
        </div>
      </div>
      <div class="field">
        <label>模型选择（下拉为已知模型，亦可选「自定义」手输 ID；右侧可拉取官方最新列表）</label>
        <div class="row">
          <select v-if="!customModel" :value="settings.llmModel" @change="onPickModel">
            <option v-for="m in settings.availableModels" :key="m" :value="m">{{ m }}</option>
            <option
              v-if="settings.llmModel && !settings.availableModels.includes(settings.llmModel)"
              :value="settings.llmModel"
            >
              {{ settings.llmModel }}（当前值，不在已知清单）
            </option>
            <option value="__custom__">自定义模型 ID…</option>
          </select>
          <template v-else>
            <input v-model="settings.llmModel" type="text" placeholder="deepseek-flash" />
            <button class="ghost" @click="customModel = false">选已有</button>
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

    <div class="actions">
      <button class="primary" @click="onSave">保存设置</button>
      <span v-if="saved" class="saved">已保存</span>
    </div>
  </div>
</template>

<style scoped>
.settings-wrap {
  max-width: 560px;
  margin: 0 auto;
  padding: 24px;
}
h2 {
  margin: 0 0 20px;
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
.guide-link {
  color: #2b6cff;
  text-decoration: none;
  font-weight: 500;
}
.guide-link:hover {
  text-decoration: underline;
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
.field input {
  width: 100%;
  padding: 8px 10px;
  border: 1px solid #ddd;
  border-radius: 6px;
  box-sizing: border-box;
  font-size: 14px;
}
.row {
  display: flex;
  gap: 8px;
}
.row input {
  flex: 1;
}
.ghost {
  padding: 8px 12px;
  border: 1px solid #ddd;
  border-radius: 6px;
  background: #fff;
  cursor: pointer;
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
.field-desc code {
  background: #f1f5f9;
  padding: 2px 4px;
  border-radius: 4px;
  color: #0f172a;
}
</style>
