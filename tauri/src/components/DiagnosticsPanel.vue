<script setup lang="ts">
/**
 * 诊断面板（§18 P4）。
 *
 * 设计约束：**后端挂掉时它必须照样能打开**——所有数据都取自前端已持有的状态
 * （store.diagnostics），这里不发任何 RPC。用户来开这个面板，往往正是因为
 * 后端连不上，这时候再依赖后端就等于没有面板。
 */
import { computed, ref } from "vue";
import { useAppStore } from "@/stores/app";
import { MessagePlugin } from "tdesign-vue-next";
import { formatDiagnostics, formatScreenDump, fmtTime } from "@/utils/diagnostics";
import { rpc, errMessage } from "@/rpc/client";

const props = defineProps<{ visible: boolean }>();
const emit = defineEmits<{ (e: "update:visible", v: boolean): void }>();

const store = useAppStore();
const d = computed(() => store.diagnostics as any);
const report = computed(() => formatDiagnostics(d.value));
/** 后端告警逐行渲染成一段文本；组件只管排版，格式规则与「复制报告」保持一致。 */
const notesText = computed(() =>
  (d.value.backendNotes ?? [])
    .map((n: any) => `[${fmtTime(n.ts)}] ${n.level} ${n.logger}: ${n.message}`)
    .join("\n")
);
const textarea = ref<HTMLTextAreaElement | null>(null);

function yn(v: boolean): string {
  return v ? "已授权" : "未授权";
}

async function copyReport() {
  try {
    await navigator.clipboard.writeText(report.value);
    MessagePlugin.success("诊断信息已复制");
  } catch {
    // WKWebView 里 clipboard 可能被拒；退化为全选，让用户自己 Cmd+C。
    textarea.value?.focus();
    textarea.value?.select();
    MessagePlugin.info("已全选，请按 ⌘C 复制");
  }
}

/**
 * 「看屏幕」：抓一次当前屏幕的 OCR 全文 + 坐标。
 *
 * 这是唯一一个**必须调后端**的功能（其余诊断都取自前端已有状态），所以只在用户
 * 主动点的时候调；后端挂了就报错，不影响面板本身打开。
 */
const screenText = ref("");
const screenBusy = ref(false);

/**
 * 「后台自检」：按窗口抓一帧（窗口被别的窗口盖住也能抓），再做 OCR。
 *
 * 这是回答「挂机时能不能干别的」的唯一可靠办法——能不能后台跑取决于游戏本身：
 * 被完全遮住还渲不渲染、认不认投递过去的鼠标事件。这里只把事实摆出来。
 */
const bgText = ref("");
const bgBusy = ref(false);

async function probeBackground() {
  if (bgBusy.value) return;
  bgBusy.value = true;
  bgText.value = "抓取中…";
  try {
    const r: any = await rpc.request("app.backgroundProbe", {});
    const lines = [
      `窗口属主：${r?.owner || "（未知）"}`,
      `结果：${r?.ok ? "抓到了" : "失败"}  ${r?.reason ?? ""}`,
      r?.ok ? `尺寸：${r.w}×${r.h}  亮度均值 ${r.mean}  标准差 ${r.std}` : "",
      r?.ok && r.looks_blank ? "⚠ 画面几乎全黑/纯色 —— 窗口被遮住后大概率停止渲染，后台截图不可用" : "",
      r?.ok ? `识别到 ${r.texts} 段文字` : "",
      r?.ocrError ? `OCR 出错：${r.ocrError}` : "",
      ...(r?.allTexts ?? []).map((t: string, i: number) => `  ${i + 1}. ${t}`),
    ].filter(Boolean);
    bgText.value = lines.join("\n");
  } catch (e) {
    bgText.value = "后台自检失败：" + errMessage(e);
  } finally {
    bgBusy.value = false;
  }
}

/**
 * 「后台按键自检」：把 F 直接投递给游戏进程（不移动光标、不抢焦点）。
 *
 * 截图那半已经验证可行，这半是最后一个未知数：游戏认不认投递过来的按键。
 * 判读办法——在局内点它，看「购买经验」的数字有没有变。变了就是认。
 */
const keyText = ref("");
const keyBusy = ref(false);

async function probeBackgroundKey() {
  if (keyBusy.value) return;
  keyBusy.value = true;
  keyText.value = "投递中…";
  try {
    const r: any = await rpc.request("app.backgroundKeyProbe", { key: "F" });
    keyText.value = r?.ok
      ? `已向 pid=${r.pid} 投递「${r.key}」(keycode=${r.keycode})。\n去看游戏里「购买经验」的数字变没变：变了=游戏认投递的按键`
      : `投递失败：${r?.reason ?? "未知原因"}`;
  } catch (e) {
    keyText.value = "后台按键自检失败：" + errMessage(e);
  } finally {
    keyBusy.value = false;
  }
}

async function dumpScreen() {
  if (screenBusy.value) return;
  screenBusy.value = true;
  try {
    const r = await rpc.request("app.screenDump", {});
    screenText.value = formatScreenDump(r);
  } catch (e) {
    MessagePlugin.error("看屏幕失败：" + errMessage(e));
  } finally {
    screenBusy.value = false;
  }
}

async function copyScreen() {
  try {
    await navigator.clipboard.writeText(screenText.value);
    MessagePlugin.success("已复制屏幕识别结果");
  } catch {
    MessagePlugin.info("复制失败，请手动选中");
  }
}

function close() {
  emit("update:visible", false);
}
</script>

<template>
  <t-dialog
    :visible="props.visible"
    header="诊断信息"
    width="640px"
    :footer="false"
    @close="close"
  >
    <div class="af-diag">
      <div class="af-diag-actions">
        <t-button size="small" variant="outline" @click="copyReport">复制全部</t-button>
        <t-button size="small" variant="outline" :loading="screenBusy" @click="dumpScreen">
          看屏幕
        </t-button>
        <t-button size="small" variant="outline" :loading="bgBusy" @click="probeBackground">
          后台自检
        </t-button>
        <t-button size="small" variant="outline" :loading="keyBusy" @click="probeBackgroundKey">
          后台按键
        </t-button>
        <span style="flex: 1" />
        <t-button size="small" variant="text" @click="close">关闭</t-button>
      </div>

      <div v-if="screenText" class="af-block" style="margin-bottom: 10px">
        <div class="af-block-head">
          屏幕识别结果（判据不成立时看这里：没识别到 / 被搜索范围滤掉）
          <button class="af-link" style="margin-left: 6px" @click="copyScreen">复制</button>
        </div>
        <pre style="max-height: 220px">{{ screenText }}</pre>
      <pre v-if="bgText" class="af-diag-dump">{{ bgText }}</pre>
      <pre v-if="keyText" class="af-diag-dump">{{ keyText }}</pre>
      </div>

      <div :class="['af-conn-row', d.connected ? 'ok' : 'bad']">
        <b>{{ d.connected ? "● 已连接后端" : "○ 未连接后端" }}</b>
        <span v-if="d.rpcDownCount" class="af-dim">
          累计断连 {{ d.rpcDownCount }} 次 · 最近断开 {{ fmtTime(d.rpcDownAt) }} ·
          最近恢复 {{ fmtTime(d.lastRecoveredAt) }}
        </span>
      </div>

      <table class="af-tbl">
        <tbody>
          <tr>
            <th>版本 / 协议</th>
            <td>
              {{ d.appVersion }} ·
              <span :class="{ bad: !d.protocolOk }">
                协议 v{{ d.protocolExpected }}{{ d.protocolOk ? " 匹配" : " 不匹配" }}
              </span>
            </td>
          </tr>
          <tr>
            <th>权限</th>
            <td>
              <span :class="{ bad: !d.permissions.accessibility }">辅助功能 {{ yn(d.permissions.accessibility) }}</span>
              ·
              <span :class="{ bad: !d.permissions.inputMonitoring }">输入监控 {{ yn(d.permissions.inputMonitoring) }}</span>
              ·
              <span :class="{ bad: !d.permissions.screenRecording }">屏幕录制 {{ yn(d.permissions.screenRecording) }}</span>
            </td>
          </tr>
          <tr>
            <th>工作流</th>
            <td>{{ d.workflowName || "(未命名)" }} · 节点 {{ d.nodeCount }}（启用 {{ d.enabledNodeCount }}）</td>
          </tr>
          <tr>
            <th>节点类型</th>
            <td>{{ d.definitionCount }} 种（来自后端 nodes.definitions）</td>
          </tr>
          <tr>
            <th>基点</th>
            <td>{{ d.base.x }}, {{ d.base.y }}</td>
          </tr>
          <tr>
            <th>定时</th>
            <td>
              {{ d.scheduleMode || "未配置" }}
              <span v-if="d.nextFire" class="af-dim">· 下次 {{ d.nextFire }}</span>
            </td>
          </tr>
          <tr>
            <th>运行 / 录制</th>
            <td>{{ d.running ? "运行中" : "空闲" }} / {{ d.recording ? "录制中" : "未录制" }}</td>
          </tr>
          <tr>
            <th>事件缓冲</th>
            <td>
              {{ d.recordBufferCount }} / {{ d.recordBufferLimit }}
              <span class="af-dim">（完整数据在后端，此处仅实时预览）</span>
            </td>
          </tr>
        </tbody>
      </table>

      <div v-if="d.lastError" class="af-block err">
        <div class="af-block-head">最近错误</div>
        <pre>{{ d.lastError }}</pre>
      </div>

      <div v-if="d.backendNotes?.length" class="af-block warn">
        <div class="af-block-head">
          后端告警（{{ d.backendNotes.length }} 条，新的在前）
        </div>
        <pre>{{ notesText }}</pre>
        <div class="af-dim">
          这类告警是「不报错、只是点歪/找不到」的静默失败线索——例如模板图失效、
          模板与屏幕像素密度不一致。完整日志见 ~/Library/Logs/autoflow-tauri.log。
        </div>
      </div>
      <div v-else class="af-dim af-nodetail">暂无后端告警。</div>

      <div v-if="d.rpcDownDetail" class="af-block">
        <div class="af-block-head">最近断连详情（含查找路径与 sidecar stderr）</div>
        <pre>{{ d.rpcDownDetail }}</pre>
      </div>
      <div v-else class="af-dim af-nodetail">
        暂无断连记录。后端异常退出时，这里会显示 Rust 侧记录的查找路径与 sidecar 最后几行日志。
      </div>

      <textarea ref="textarea" class="af-raw" readonly :value="report" rows="6" />
    </div>
  </t-dialog>
</template>

<style scoped>
.af-diag {
  font-size: 13px;
}
.af-diag-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 8px;
}
/* 「复制」这类内联动作：长得像链接，不要抢主按钮的视觉重量 */
.af-link {
  border: 0;
  background: none;
  padding: 0;
  color: var(--td-brand-color, #0052d9);
  font-size: 13px;
  cursor: pointer;
}
.af-link:hover {
  text-decoration: underline;
}
/* 「看屏幕 / 后台自检」的结果块：等宽、限高、可滚——OCR 一次能吐几十行，
   不限高会把整个面板顶到看不见下面的按钮 */
.af-diag-dump {
  margin: 6px 0 0;
  padding: 8px;
  max-height: 220px;
  overflow: auto;
  background: var(--td-bg-color-secondarycontainer, #f3f3f3);
  border-radius: 6px;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 12px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-all;
}
.af-conn-row {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
  padding: 6px 8px;
  border-radius: 6px;
  margin-bottom: 10px;
}
.af-conn-row.ok {
  background: #eaf7ef;
  color: #057a4a;
}
.af-conn-row.bad {
  background: #fdecee;
  color: #c0392b;
}
.af-tbl {
  width: 100%;
  border-collapse: collapse;
  margin-bottom: 10px;
}
.af-tbl th {
  text-align: left;
  font-weight: 400;
  color: #888;
  white-space: nowrap;
  padding: 3px 10px 3px 0;
  vertical-align: top;
  width: 92px;
}
.af-tbl td {
  padding: 3px 0;
  color: #333;
}
.bad {
  color: #e34d59;
}
.af-dim {
  color: #999;
  font-size: 11px;
}
.af-block {
  margin-bottom: 8px;
}
.af-block-head {
  font-size: 11px;
  color: #888;
  margin-bottom: 3px;
}
.af-block pre {
  margin: 0;
  max-height: 140px;
  overflow: auto;
  background: #f7f8fa;
  border: 1px solid #eceef1;
  border-radius: 6px;
  padding: 6px 8px;
  font-size: 11px;
  white-space: pre-wrap;
  word-break: break-all;
}
.af-block.err pre {
  background: #fdecee;
  border-color: #f7c9cd;
}
.af-block.warn pre {
  background: #fdf6e6;
  border-color: #f0dcb0;
}
.af-nodetail {
  margin-bottom: 8px;
}
.af-raw {
  width: 100%;
  box-sizing: border-box;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 11px;
  color: #666;
  border: 1px solid #eceef1;
  border-radius: 6px;
  padding: 6px 8px;
  resize: vertical;
}
</style>
