<script setup lang="ts">
// 流程图画布（v4）。替代原来的线性节点列表 NodeList.vue。
//
// 为什么必须是画布而不是列表：v3 的「有序列表 + run_when 门控」只能表达
// 「某个全局条件成立/不成立时，后续节点跑不跑」——同一条件下所有节点共用
// 一个标志，无法表达「成立走 A 组、不成立走 B 组、两组再汇合」。
// 换成 节点 + 有向边 之后，这些都是一等公民。
//
// 后端是唯一真源：这里只把 store 里的工作流投影成画布的 nodes/edges，
// 任何交互都发 RPC、等响应回来再刷新。**不在本地乐观改边**——
// 乐观改完之后如果后端拒绝（自环、节点已删），画布会停在和后端不一致的状态。
import { computed, nextTick, ref, shallowRef, watch } from "vue";
import {
  VueFlow,
  Handle,
  Position,
  ConnectionMode,
  MarkerType,
  type Connection,
  type EdgeChange,
  type NodeChange,
  type NodeDragEvent,
  type NodeMouseEvent,
  type VueFlowStore,
} from "@vue-flow/core";
import { Background } from "@vue-flow/background";
import { Controls } from "@vue-flow/controls";
import { MessagePlugin } from "tdesign-vue-next";
import { useAppStore } from "@/stores/app";
import { errMessage } from "@/rpc/client";
import { PORT_OUT, portLabel, exitPorts, canConnectFrom, canConnectTo, liveEdges,
         TARGET_SIDES, TARGET_SIDE_LEFT, TARGET_SIDE_TOP, TARGET_SIDE_BOTTOM,
         normalizeTargetSide } from "@/flow/ports";
import { nodeSummary } from "@/flow/summary";
import { createFitOnce } from "@/flow/fitOnce";
import { edgesOnCycles } from "@/flow/cycle";

const store = useAppStore();

/** 自定义节点类型名。用常量而不是到处写字面量，改名时不会漏掉一处。 */
const NODE_TYPE = "af";
/**
 * 目标手柄的 id **就是落点侧名**（`left`/`top`/`bottom`）。
 *
 * 两侧同名有两个好处：`Edge.dst_side` 存什么、`targetHandle` 就传什么，中间
 * 不需要映射表；也就不存在「映射表和手柄对不上」这种只能靠肉眼发现的错。
 *
 * ⚠️ 各侧必须用**不同的 id**。Vue Flow 解析边的锚点走的是
 * `handles.find(h => h.id === handleId)`——同 id 只会命中**第一个**（DOM 顺序）。
 * 若共用一个 id：拖拽预览连在你松手的那一侧、松手后边却跳到第一个手柄上，
 * 用户会看到连线「跳」一下。这正是落点侧值得持久化的原因。
 *
 * 没有「右侧」的理由见 `@/flow/ports` 的说明（右边是输出侧，会与出口手柄同点重合）。
 */
const TARGET_SIDE_POSITION: Record<string, Position> = {
  [TARGET_SIDE_LEFT]: Position.Left,
  [TARGET_SIDE_TOP]: Position.Top,
  [TARGET_SIDE_BOTTOM]: Position.Bottom,
};

const flow = shallowRef<VueFlowStore | null>(null);
const wrapEl = ref<HTMLElement | null>(null);

const defs = computed(() => store.nodeDefsByName);

/** 节点投影。每次重建新对象：Vue Flow 会往收到的节点上挂 dimensions/selected 等字段，
 *  直接传 store 里的对象等于让库改真源。 */
const vNodes = computed(() =>
  store.workflow.nodes.map((n) => ({
    id: n.uid,
    type: NODE_TYPE,
    position: { x: n.x ?? 0, y: n.y ?? 0 },
    data: {
      type: n.type,
      enabled: n.enabled,
      typeName: defs.value[n.type]?.name ?? n.type,
      customName: (n.name || "").trim(),
      summary: nodeSummary(n, defs.value),
      isEntry: store.entryUid === n.uid,
      exits: exitPorts(n.type, n.params?.case_count),
      canIn: canConnectTo(n.type),
      canOut: canConnectFrom(n.type),
    },
  }))
);

/**
 * 被标红的边 id（刚连出来的那个环）。**纯画布视图态**，不进 store、不落盘：
 * 它是「刚才那一下」的反馈，不是工作流的属性。
 *
 * 由 `onConnect` 写入、由**下一次交互**清掉（起一条新连线 / 点空白 / 点节点 /
 * 拖节点）。用「下一次交互」而不是定时器：定时器要么太短（还没看清就没了）、
 * 要么太长（挡着后面的操作），而「我动手了就说明我看完了」是确定的信号，
 * 也不需要为它引入一个可能泄漏的 `setTimeout`。
 */
const cycleIds = ref<string[]>([]);

function clearCycleHighlight() {
  if (cycleIds.value.length) cycleIds.value = [];
}

/**
 * 「常驻标出所有环」开关。**默认关**，且是**纯画布视图态**（不进 store、不落盘）：
 * 它是看图的辅助，不是工作流的属性，也不该改变保存下来的文件。
 *
 * 为什么默认关而不是常开：环在 v4 是合法的，一份正常工作流里也可能有回边
 * （「等到条件成立再往下走」只能这么表达）。常开会把合法的回边也涂红，
 * 等于把「这里可能有错」的暗示强加给每一份文件。默认关 = 「我要看的时候才看」。
 *
 * 它解决的是 `cycleIds` 覆盖不到的场景：**打开一份别人的文件 / 手工编辑过的 json
 * 时想知道环在哪**。那种时候没有任何「刚连上的边」，`cycleIds` 永远是空的。
 */
const showCycles = ref(false);

/**
 * 常驻模式下**所有**环上的边（id 集合）。
 *
 * 与 `cycleIds` 分开、不合并成一个状态，因为两者的**生命周期完全不同**：
 * - `cycleIds`：「刚才那一下」的反馈，**下一次交互就清**；
 * - 这个：跟着开关走，只要开着就一直在，且**随工作流变化实时重算**
 *   （所以它是 `computed` 而不是一次性快照——用户开着手动删掉一条边，
 *   环没了，红色也要跟着没）。
 *
 * ⚠️ `clearCycleHighlight()` **绝不能**顺手把它也清掉，否则开关就白开了
 * （每次点空白红标记都消失，用户会以为开关坏了）。
 */
const cycleAllIds = computed(() => {
  if (!showCycles.value) return new Set<string>();
  const edges = liveEdges(store.workflow.nodes, store.workflow.edges);
  return new Set(edgesOnCycles(edges).map(edgeId));
});

/**
 * 开关按钮的文案。开着的时候**带上条数**：用户点了开关却什么都没变红时，
 * 得能分清是「确实没有环」还是「开关没生效」——「标出环（0）」和「标出环（3）」
 * 是完全不同的两个信息。
 */
const cycleToggleLabel = computed(() =>
  showCycles.value ? `标出环（${cycleAllIds.value.size}）` : "标出环"
);

/**
 * 边在画布上的 id。
 *
 * `vEdges` 与「把环上的边标出来」都要用这个格式——**两处各写一份迟早会漂**，
 * 而漂了的表现是「提示说有环、画布上却一条都没标红」，用户只会觉得提示是错的。
 * 后端不认这个 id（它按 `(src, port)` 寻址），所以格式由前端自己定。
 */
function edgeId(e: { src: string; port: string }): string {
  return `${e.src}|${e.port}`;
}

/**
 * 边投影。只渲染**活边**——定义在 `liveEdges`（`@/flow/ports`），一句话是
 * 「两端节点都在、且出口名对源节点合法」。三类边因此不渲染：
 *
 * - `dst` 为空：后端允许存「这个出口留空」，它与「这条边不存在」在执行上等价，
 *   画布上画一条没有终点的线只会让人以为连上了。（空串不是任何节点的 uid，
 *   所以被「两端节点都在」这一条顺带排除。）
 * - 源节点/目标节点已不在：手工编辑的 json 才可能出现，画出来是悬空的。
 * - 出口名对源节点已不合法（如 `case_count` 从 5 调回 3）：那个手柄不存在，
 *   Vue Flow 找不到锚点，会在控制台刷告警且画在奇怪的位置。
 *   **边本身留着**——把 `case_count` 调回去它还在，只是执行器不会走到
 *   （分支不会发出那个出口），这正是「不删数据、只不显示」的预期行为。
 *
 * 过滤逻辑抽到 `liveEdges` 是因为**环检测要用同一套判断**：各写一份迟早会漂，
 * 而漂了的表现是「画布上看着没环、却提示有环」——这种没人能想明白的现象。
 *
 * 环上的边（`cycleIds` 或常驻的 `cycleAllIds`）换成红色加粗 + 虚线流动：刚连出环时
 * 只报两个节点名，节点一多用户照样找不到那条回路——**提示要落到具体的东西上**。
 *
 * 两个来源取**并集**而不是互相覆盖：常驻开关开着时又连出一条新环，那条新环的边
 * 本来就在常驻集合里（`edgesOnCycles` 算的是整张图），并集只是让「刚连的那一下」
 * 在开关关掉后仍然可见——这正是 `cycleIds` 存在的意义。
 */
const vEdges = computed(() => {
  const hot = new Set(cycleIds.value);
  for (const id of cycleAllIds.value) hot.add(id);
  const out = [];
  for (const e of liveEdges(store.workflow.nodes, store.workflow.edges)) {
    const id = edgeId(e);
    const inLoop = hot.has(id);
    out.push({
      id,
      source: e.src,
      target: e.dst,
      sourceHandle: e.port,
      targetHandle: normalizeTargetSide(e.dst_side),
      label: portLabel(e.port),
      labelBgStyle: { fill: "#ffffff", fillOpacity: 0.85 },
      labelStyle: { fontSize: "10px", fill: inLoop ? "#c9353f" : "#64748b" },
      style: inLoop
        ? { stroke: "#e34d59", strokeWidth: 2.4 }
        : { stroke: "#94a3b8", strokeWidth: 1.4 },
      // 虚线流动（库自带 `.vue-flow__edge.animated`）。静止的红线在一屏边里
      // 仍然可能被忽略，动起来才一眼能认出来。
      animated: inLoop,
      markerEnd: MarkerType.ArrowClosed,
    });
  }
  return out;
});

// ---- 交互 ----

/**
 * 自环在这里就拦掉。
 * 后端也会拒（`edge.add` 里判 src == dst），但在那里拒是「先连上、再被弹回」，
 * 画布会闪一下；这里直接不让连，手感干净。
 * 其余合法性（出口名、目标是否存在）由手柄本身保证——结束节点没有源手柄、
 * 开始节点没有目标手柄，连不出来。
 */
function isValidConnection(c: Connection): boolean {
  return c.source !== c.target;
}

/**
 * 是否正在拖一条连线。拖拽期间把上/下两个淡显的落点手柄提亮。
 *
 * 平时淡显是为了不让每个节点都挂三个圆点显得乱，但**拖拽时正是用户最需要
 * 看见落点的时候**——这时候还淡显等于「有落点却看不见」，用户会以为
 * 只能连到左边，这个功能就白加了。所以：静止时淡、悬停时亮、拖拽时全亮。
 */
const connecting = ref(false);
function onConnectStart() {
  connecting.value = true;
  // 又动手连线了，说明上一个环用户已经看过了。
  clearCycleHighlight();
}
function onConnectEnd() {
  connecting.value = false;
}

/** 节点在提示文案里的显示名：自定义名优先，否则用类型名——与卡片上显示的完全一致。 */
function nodeLabel(uid: string): string {
  const n = store.workflow.nodes.find((x) => x.uid === uid);
  if (!n) return uid;
  return (n.name || "").trim() || defs.value[n.type]?.name || n.type;
}

function onConnect(c: Connection) {
  const port = c.sourceHandle || PORT_OUT;
  // 落点侧就是松手的那个手柄 id（两侧同名，无需映射）。缺省时收敛到默认侧。
  const side = normalizeTargetSide(c.targetHandle);
  void store
    .addEdge(c.source, c.target, port, side)
    .then(({ replaced, cycleEdges }) => {
      // 一个出口只允许一条边，后连的替换先连的。不说一声的话，
      // 用户会以为「连了两条」，实际旧的那条已经没了。
      if (replaced) MessagePlugin.info(`已替换「${portLabel(port)}」出口原有的连线`);
      // 成环**只提示、不拦**：回边是 v4 里表达循环的唯一方式（「等到条件成立再
      // 往下走」这类流程必须有它），拦掉就等于把合法用法一起挡了。
      // 但「故意做循环」和「连错成环」在画布上长得一样，区别要到运行时撞
      // 10000 步上限才显现——那时用户已经不知道是哪一步连错的，所以当场提一句。
      // 文案说「出现了环」而不是「这是死循环」：分支没被选中的 case 上的环
      // 永远不会走到，静态判定死循环是不可判定的。
      if (cycleEdges) {
        // 光报两个节点名，节点一多用户照样找不到那条回路——把环上的边标出来，
        // 提示才落到具体的东西上。下一次交互时清掉（见 clearCycleHighlight）。
        cycleIds.value = cycleEdges.map(edgeId);
        MessagePlugin.warning(
          `「${nodeLabel(c.source)} → ${nodeLabel(c.target)}」让流程里出现了环，` +
            `环上的连线已标红，确认这是想要的循环、而不是连错`
        );
      }
    })
    .catch((e) => MessagePlugin.error("连线失败：" + errMessage(e)));
}

/**
 * 拖拽**结束**才落库。逐帧上报会把整份工作流广播几十次，
 * workflow.changed 刷满通知队列，把运行状态类通知挤掉。
 */
function onNodeDragStop(e: NodeDragEvent) {
  clearCycleHighlight();
  void store
    .setNodePos(e.node.id, e.node.position.x, e.node.position.y)
    .catch((err) => MessagePlugin.error("保存位置失败：" + errMessage(err)));
}

function onNodeClick(e: NodeMouseEvent) {
  clearCycleHighlight();
  store.selectNode(store.indexOfUid(e.node.id));
}

function onPaneClick() {
  clearCycleHighlight();
  store.selectNode(-1);
}

/**
 * 画布内的删除（选中后按 Delete）走和后端一样的两条路径：删节点 / 删边。
 *
 * 一次可能来**多个** remove（Shift 多选 / 框选后按 Delete）。这里必须**串行
 * await**：早先写成 `void removeByUid(ch.id)` 并发发出，每个请求都按同一份
 * 「删除前」的节点列表把 uid 换算成下标 → 第二笔起下标错位，后端删掉的是
 * **别的节点**且不报错。现在寻址已改成 uid（后端不再依赖下标），但**仍然串行**：
 * 并发的 `workflow.changed` 会互相覆盖前端状态，画布会闪一下。
 */
async function onNodesChange(changes: NodeChange[]) {
  for (const ch of changes) {
    if (ch.type === "remove") await removeByUid(ch.id);
  }
}

function onEdgesChange(changes: EdgeChange[]) {
  for (const ch of changes) {
    if (ch.type !== "remove") continue;
    const port = ch.sourceHandle || PORT_OUT;
    void store
      .removeEdge(ch.source, port)
      .catch((e) => MessagePlugin.error("删除连线失败：" + errMessage(e)));
  }
}

async function removeByUid(uid: string) {
  // 前端不认识这个 uid 就静默跳过：重复的 remove 事件（或别处已经删掉）不该
  // 给用户弹一个「删除失败」。注意这里只用来判「有没有这个节点」，
  // **不再把 uid 换算成下标送给后端**——见 store.removeNode 的说明。
  if (store.indexOfUid(uid) < 0) return;
  try {
    await store.removeNode(uid);
  } catch (e) {
    MessagePlugin.error("删除失败：" + errMessage(e));
  }
}

async function toggleByUid(uid: string, v: boolean) {
  if (store.indexOfUid(uid) < 0) return;
  try {
    await store.toggleNode(uid, v);
  } catch (e) {
    MessagePlugin.error("切换失败：" + errMessage(e));
  }
}

// 改名：画布上双击节点名就地编辑
const renamingUid = ref("");
const renameText = ref("");
const renameEl = ref<HTMLInputElement | null>(null);

function startRename(uid: string, current: string) {
  renamingUid.value = uid;
  renameText.value = current;
  void nextTick(() => {
    renameEl.value?.focus();
    renameEl.value?.select();
  });
}

async function commitRename(uid: string, fallback: string) {
  if (renamingUid.value !== uid) return;
  renamingUid.value = "";
  const name = renameText.value.trim();
  if (name === fallback) return;
  if (store.indexOfUid(uid) < 0) return;
  try {
    await store.renameNode(uid, name);
  } catch (e) {
    MessagePlugin.error("改名失败：" + errMessage(e));
  }
}

// ---- 节点列表：直接定位，不用在图上找 ----
//
// 图一大（江湖弈 20+ 个节点、分支线互相跨）就根本找不到要改的那个。
// 列表按名字/类型搜，点一下选中并把视图移到它身上。
const nodeListOpen = ref(false);
const nodeQuery = ref("");

const nodeList = computed(() => {
  const typeName = new Map(store.definitions.map((d) => [d.type, d.name]));
  const kw = nodeQuery.value.trim().toLowerCase();
  return store.workflow.nodes
    .map((n, i) => ({ n, i, typeName: typeName.get(n.type) ?? n.type }))
    .filter(({ n, typeName: tn }) => {
      if (!kw) return true;
      return `${n.name ?? ""} ${tn} ${n.type}`.toLowerCase().includes(kw);
    });
});

/** 选中第 i 个节点，并把画布视图移到它中间（保持当前缩放）。 */
function focusNode(i: number) {
  const n = store.workflow.nodes[i];
  if (!n) return;
  store.selectNode(i);
  const fnode = flow.value?.findNode?.(n.uid);
  const w = fnode?.dimensions?.width ?? 180;
  const h = fnode?.dimensions?.height ?? 80;
  const zoom = flow.value?.getViewport?.().zoom ?? 1;
  void flow.value?.setCenter?.((n.x ?? 0) + w / 2, (n.y ?? 0) + h / 2, {
    zoom,
    duration: 250,
  });
}

// ---- 添加节点 ----
//
// 节点类型已经有 14 种，平铺一个下拉里找起来太慢（还会继续加）。
// 按用途分成四组 + 可输入搜索：找不到就打字（「录」「文」「分支」都能命中）。
const NODE_GROUPS: { label: string; types: string[] }[] = [
  { label: "流程", types: ["start", "end", "condition", "condition_group", "branch", "delay", "note"] },
  { label: "操作", types: ["mouse", "keyboard"] },
  { label: "识别", types: ["ocr_click", "image_click", "yolo_click", "text_absent"] },
  { label: "录制", types: ["record_replay"] },
];

/** 后端新增了节点类型但这里没归类时，不能让它在下拉里悄悄消失 → 归到「其他」。 */
const nodeGroups = computed(() => {
  const defs = store.definitions;
  const byType = new Map(defs.map((d) => [d.type, d]));
  const used = new Set<string>();
  const groups = NODE_GROUPS.map((g) => {
    const items = g.types.map((t) => byType.get(t)).filter(Boolean) as typeof defs;
    for (const d of items) used.add(d.type);
    return { label: g.label, items };
  }).filter((g) => g.items.length > 0);
  const rest = defs.filter((d) => !used.has(d.type));
  if (rest.length) groups.push({ label: "其他", items: rest });
  return groups;
});

/**
 * 新节点落在**当前视口中心**，而不是固定的 (80, 80)。
 *
 * 画布可以平移缩放，固定坐标在用户把视野挪走之后会落在屏幕外——
 * 表现就是「点了添加，什么都没发生」，而节点其实加上了。
 */
function newPos(): { x: number; y: number } {
  const vp = flow.value?.getViewport?.() ?? { x: 0, y: 0, zoom: 1 };
  const zoom = Number(vp.zoom) || 1;
  const el = wrapEl.value;
  const w = el?.clientWidth || 640;
  const h = el?.clientHeight || 420;
  // 屏幕坐标 → 画布坐标：先减去视口平移，再除以缩放
  const cx = (w / 2 - (Number(vp.x) || 0)) / zoom;
  const cy = (h / 2 - (Number(vp.y) || 0)) / zoom;
  // 错开一点，连点添加时不会叠成一个点
  const j = (store.workflow.nodes.length % 5) * 26;
  return { x: Math.round(cx - 70 + j), y: Math.round(cy - 18 + j) };
}

async function onAdd(type: string) {
  try {
    const p = newPos();
    const idx = await store.addNode(type, p.x, p.y);
    store.selectNode(idx);
  } catch (e) {
    MessagePlugin.error("添加失败：" + errMessage(e));
  }
}

/** 可以标记**多个**：同一件事常有多个入口（觉障林开一局有「开始匹配」和「再来一局」两条）。 */
const roundUids = computed<string[]>(() => store.workflow.round_uids ?? []);
const roundMarked = computed(() => {
  const sel = store.selectedNode;
  return !!sel && roundUids.value.includes(sel.uid);
});
const roundTip = computed(() => {
  const names = roundUids.value
    .map((u) => store.workflow.nodes.find((x: any) => x.uid === u))
    .filter(Boolean)
    .map((n: any) => n.name || n.type);
  if (!names.length) {
    return (
      "选中一个节点后点这里：它的每次执行算一轮（可标多个），配合运行面板的「跑 N 轮后停」使用。" +
      "注意它同时也是**停下来时的位置**——要选在「手上没有任务」的地方，别选中途节点"
    );
  }
  return (
    `当前计一轮的节点：${names.join("、")}。跑满后会停在这里，` +
    "所以要确保停在这里时手上没有未完成的任务；再点已标记的节点可取消"
  );
});

const roundEndUids = computed<string[]>(() => store.workflow.round_end_uids ?? []);
const roundEndMarked = computed(() => {
  const sel = store.selectedNode;
  return !!sel && roundEndUids.value.includes(sel.uid);
});

async function toggleRoundEnd() {
  const sel = store.selectedNode;
  if (!sel) return;
  const cur = roundEndUids.value;
  const next = cur.includes(sel.uid) ? cur.filter((u) => u !== sel.uid) : [...cur, sel.uid];
  await store.setRoundEndUids(next);
}

async function toggleRound() {
  const sel = store.selectedNode;
  if (!sel) return;
  const cur = roundUids.value;
  const next = cur.includes(sel.uid) ? cur.filter((u) => u !== sel.uid) : [...cur, sel.uid];
  await store.setRoundUids(next);
}

async function markStart() {
  const uid = store.selectedNode?.uid;
  if (!uid) return;
  try {
    await store.setStart(uid);
  } catch (e) {
    MessagePlugin.error("设置起点失败：" + errMessage(e));
  }
}

async function clearStart() {
  try {
    await store.setStart("");
  } catch (e) {
    MessagePlugin.error("恢复默认起点失败：" + errMessage(e));
  }
}

// ---- 视口 ----

// 首次拿到非空工作流时自动适应一下视野。只在「从空变非空」时做，
// 否则每次编辑都会把用户刚调整好的视野拉走。
//
// 状态机本体在 @/flow/fitOnce（纯模块，可被单测钉住）。这里只负责把两个
// **必须分开**的时机接上：
//   maybeFit() —— store 里有节点了（数据到位）
//   tryFit()   —— Vue Flow 发 nodes-initialized（尺寸量完，这时 fit 才有意义）
// 早先把它写成「数据一到就 nextTick(fitView)」，节点尺寸还没量，等于没调——
// 表现是打开已有工作流后只看到左上角一两个节点，其余在视野外。
const fitOnce = createFitOnce(() => void flow.value?.fitView({ padding: 0.2 }));

function maybeFit() {
  fitOnce.request(store.workflow.nodes.length > 0);
}

/**
 * 真正执行 fitView 的时机。**必须等 Vue Flow 量完节点尺寸**才能调。
 *
 * 正确信号是 `nodesInitialized`：它在**所有节点都有非零尺寸**时才发；新增节点会
 * 先把它落回 false、量完再变 true，所以每次拿到新节点都能等到一次。
 */
function tryFit() {
  if (!flow.value) return;
  fitOnce.commit();
}

function onFlowInit(instance: VueFlowStore) {
  flow.value = instance;
  maybeFit();
}

watch(
  () => store.workflow.nodes.length,
  (n) => {
    if (!n) {
      fitOnce.reset();
      return;
    }
    maybeFit();
  }
);
</script>

<template>
  <div ref="wrapEl" class="af-flow-wrap">
    <div class="af-flow-bar">
      <t-select
        placeholder="添加节点…（可输入）"
        :value="null"
        size="small"
        style="width: 168px"
        filterable
        @change="onAdd"
      >
        <t-option-group v-for="g in nodeGroups" :key="g.label" :label="g.label">
          <t-option v-for="d in g.items" :key="d.type" :value="d.type" :label="d.name" />
        </t-option-group>
      </t-select>
      <t-button
        size="small"
        variant="outline"
        :theme="nodeListOpen ? 'primary' : 'default'"
        :disabled="!store.workflow.nodes.length"
        title="按名字/类型搜索节点，点一下直接跳过去"
        @click="nodeListOpen = !nodeListOpen"
        >节点列表 {{ store.workflow.nodes.length }}</t-button
      >
      <t-button
        size="small"
        variant="outline"
        :disabled="store.selectedIndex < 0"
        @click="markStart"
        >设为起点</t-button
      >
      <t-button
        size="small"
        variant="outline"
        :disabled="!store.workflow.start"
        @click="clearStart"
        >默认起点</t-button
      >
      <!-- 「跑满 N 轮就停」从哪个节点数起。不同脚本的「一轮」落点不同
           （抢悬赏是「点前往」，江湖弈是「开始匹配」），只能由人来指定。 -->
      <t-button
        size="small"
        variant="outline"
        :theme="roundMarked ? 'primary' : 'default'"
        :disabled="store.selectedIndex < 0 && !roundMarked"
        :title="roundTip"
        @click="toggleRound"
        >{{ roundMarked ? '✓ 轮次起点' : roundUids.length ? `轮次起点(${roundUids.length})` : '设为轮次起点' }}</t-button
      >
      <!-- 配对计数的另一半：见到「开始」之后，再见到「结束」才算整整一轮。
           这样前期连点几次开始匹配、结算翻好几页，都只算一局。 -->
      <t-button
        size="small"
        variant="outline"
        :theme="roundEndMarked ? 'primary' : 'default'"
        :disabled="store.selectedIndex < 0 && !roundEndUids.length"
        title="配合「轮次起点」使用：先见到起点、再见到终点，才算整整一轮。不设终点时就退化成「起点每执行一次算一轮」"
        @click="toggleRoundEnd"
        >{{ roundEndMarked ? '✓ 轮次终点' : roundEndUids.length ? `轮次终点(${roundEndUids.length})` : '设为轮次终点' }}</t-button
      >
      <!-- 常驻标环开关。用「描边 + 开启时变主色」表示按下态，与旁边两个按钮同款。 -->
      <t-button
        size="small"
        variant="outline"
        :theme="showCycles ? 'primary' : 'default'"
        title="把流程里所有环上的连线标红（默认关；只影响显示，不改工作流）"
        @click="showCycles = !showCycles"
        >{{ cycleToggleLabel }}</t-button
      >
    </div>

    <div v-if="nodeListOpen" class="af-nodelist">
      <div class="af-nodelist-head">
        <input
          v-model="nodeQuery"
          class="af-nodelist-input"
          placeholder="搜索节点名 / 类型…"
          @keydown.esc.prevent="nodeListOpen = false"
        />
        <button class="af-nodelist-x" title="关闭" @click="nodeListOpen = false">×</button>
      </div>
      <div class="af-nodelist-body">
        <button
          v-for="it in nodeList"
          :key="it.n.uid"
          class="af-nodelist-row"
          :class="{ on: it.i === store.selectedIndex }"
          @click="focusNode(it.i)"
        >
          <span class="af-nodelist-idx">{{ it.i + 1 }}</span>
          <span class="af-nodelist-name">{{ it.n.name || it.typeName }}</span>
          <span class="af-nodelist-type">{{ it.typeName }}</span>
        </button>
        <div v-if="!nodeList.length" class="af-nodelist-empty">没有匹配的节点</div>
      </div>
    </div>
    <div class="af-canvas" :class="{ 'af-connecting': connecting }">
      <VueFlow
        :nodes="vNodes"
        :edges="vEdges"
        :connection-mode="ConnectionMode.Strict"
        :is-valid-connection="isValidConnection"
        :delete-key-code="'Delete'"
        :min-zoom="0.2"
        :max-zoom="2.5"
        :default-viewport="{ x: 40, y: 40, zoom: 1 }"
        @init="onFlowInit"
        @connect="onConnect"
        @connect-start="onConnectStart"
        @connect-end="onConnectEnd"
        @node-drag-stop="onNodeDragStop"
        @node-click="onNodeClick"
        @pane-click="onPaneClick"
        @nodes-change="onNodesChange"
        @edges-change="onEdgesChange"
        @nodes-initialized="tryFit"
      >
        <Background :gap="16" />
        <Controls position="bottom-right" />

        <template #node-af="p">
          <div
            class="af-gnode"
            :class="{ sel: p.selected, off: !p.data.enabled, entry: p.data.isEntry }"
          >
            <!-- 开始节点没有入边：它本身就是入口，能连进来就意味着「别处还能跳进来」，
                 而执行器只从 start 字段进——画布看着连通、实际不会执行。 -->
            <!-- 左/上/下三边都能落点：用户在哪儿松手，边就从哪一侧画进去（落点侧会持久化）。
                 左侧是默认侧、常显；上/下平时淡显、**悬停节点或正在拖连线时**变清晰
                 ——既让人发现「这里也能连」，又不至于每个节点都挂三个圆点显得乱。 -->
            <template v-if="p.data.canIn">
              <Handle
                v-for="side in TARGET_SIDES"
                :key="side"
                type="target"
                :id="side"
                :position="TARGET_SIDE_POSITION[side]"
                class="af-handle af-handle-in"
                :class="{ 'af-handle-in-extra': side !== TARGET_SIDE_LEFT }"
              />
            </template>

            <div class="af-gnode-head">
              <span v-if="p.data.isEntry" class="af-badge" title="起始节点">起</span>
              <span
                v-if="renamingUid !== p.id"
                class="af-gnode-name"
                :title="(p.data.customName || p.data.typeName) + '（双击改名）'"
                @dblclick.stop="startRename(p.id, p.data.customName)"
                >{{ p.data.customName || p.data.typeName }}</span
              >
              <input
                v-else
                ref="renameEl"
                v-model="renameText"
                class="af-rename nodrag"
                @click.stop
                @keydown.enter.prevent="commitRename(p.id, p.data.customName)"
                @keydown.esc="renamingUid = ''"
                @blur="commitRename(p.id, p.data.customName)"
              />
              <span class="af-gnode-actions nodrag">
                <t-switch
                  :value="p.data.enabled"
                  size="small"
                  @change="(v: boolean) => toggleByUid(p.id, v)"
                />
                <button class="af-del" title="删除节点" @click.stop="removeByUid(p.id)">×</button>
              </span>
            </div>

            <div v-if="p.data.summary" class="af-gnode-sum" :title="p.data.summary">
              {{ p.data.summary }}
            </div>
            <div v-if="!p.data.enabled" class="af-gnode-off">已停用（执行时跳过）</div>

            <!-- 出口。多出口时一行一个，手柄挂在行右端——都在节点中线上会叠成一坨。 -->
            <div v-if="p.data.exits.length > 1" class="af-exits">
              <div v-for="port in p.data.exits" :key="port" class="af-exit">
                <span class="af-exit-label">{{ portLabel(port) }}</span>
                <Handle
                  type="source"
                  :id="port"
                  :position="Position.Right"
                  class="af-handle af-handle-out"
                />
              </div>
            </div>
            <Handle
              v-else-if="p.data.canOut"
              type="source"
              :id="p.data.exits[0] || PORT_OUT"
              :position="Position.Right"
              class="af-handle af-handle-out"
            />
          </div>
        </template>
      </VueFlow>

      <div v-if="!store.workflow.nodes.length" class="af-flow-empty">
        画布是空的。从左上角「添加节点」开始，或打开一个已有工作流。
      </div>
    </div>
  </div>
</template>

<style scoped>
.af-flow-wrap {
  display: flex;
  flex-direction: column;
  gap: 8px;
  flex: 1;
  min-height: 0;
  position: relative; /* 节点列表面板绝对定位的参照 */
}
.af-flow-bar {
  display: flex;
  align-items: center;
  /* 工具栏有「添加节点 + 设为起点 + 默认起点 + 标出环」四个控件；窗口窄
     （或侧栏拖到最宽）时允许换行，否则最后一个会被挤出去。 */
  flex-wrap: wrap;
  gap: 6px;
  flex: none;
}
.af-nodelist {
  position: absolute;
  top: 38px;
  left: 0;
  z-index: 6;
  width: 280px;
  max-height: 55vh;
  display: flex;
  flex-direction: column;
  background: #fff;
  border: 1px solid #e3e6eb;
  border-radius: 8px;
  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.12);
}
.af-nodelist-head {
  display: flex;
  gap: 4px;
  padding: 6px;
  border-bottom: 1px solid #eef0f3;
}
.af-nodelist-input {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  padding: 4px 6px;
  border: 1px solid #dcdfe5;
  border-radius: 5px;
  outline: none;
}
.af-nodelist-x {
  border: 0;
  background: none;
  font-size: 16px;
  line-height: 1;
  color: #8a90a0;
  cursor: pointer;
  padding: 0 4px;
}
.af-nodelist-body {
  overflow-y: auto;
  padding: 2px 0;
}
.af-nodelist-row {
  display: flex;
  align-items: baseline;
  gap: 6px;
  width: 100%;
  text-align: left;
  border: 0;
  background: none;
  padding: 4px 8px;
  font-size: 12px;
  cursor: pointer;
}
.af-nodelist-row:hover {
  background: #f2f5fa;
}
.af-nodelist-row.on {
  background: #e6f0ff;
}
.af-nodelist-idx {
  color: #a0a6b3;
  font-variant-numeric: tabular-nums;
  flex: 0 0 18px;
}
.af-nodelist-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #2b2f38;
}
.af-nodelist-type {
  flex: 0 0 auto;
  color: #9aa1ae;
  font-size: 11px;
}
.af-nodelist-empty {
  padding: 8px;
  font-size: 12px;
  color: #9aa1ae;
}
.af-canvas {
  position: relative;
  flex: 1;
  min-height: 320px;
  border: 1px solid #eceef1;
  border-radius: 8px;
  background: #fbfcfd;
  overflow: hidden;
}
.af-flow-empty {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #aaa;
  font-size: 12px;
  pointer-events: none;
}

/* ---- 节点卡片 ---- */
.af-gnode {
  min-width: 148px;
  max-width: 220px;
  /* 必须是定位元素：Vue Flow 的手柄是 position:absolute，锚在**最近的定位祖先**
     上。卡片要作为「单出口手柄」和「左/上/下目标手柄」的锚点；不写的话它们会
     一路锚到 .vue-flow__node 上（位置随库的节点容器走）。多出口手柄锚在各自的
     .af-exit 行上，理由见那里。 */
  position: relative;
  background: #fff;
  border: 1px solid #dfe3e8;
  border-radius: 8px;
  padding: 6px 10px 8px;
  font-size: 12px;
  color: #1f2937;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.06);
}
.af-gnode.sel {
  border-color: #0052d9;
  box-shadow: 0 0 0 2px rgba(0, 82, 217, 0.14);
}
.af-gnode.entry {
  border-left: 3px solid #059669;
}
.af-gnode.off {
  background: #fafafa;
  color: #9aa0a6;
}
.af-gnode-head {
  display: flex;
  align-items: center;
  gap: 6px;
}
.af-badge {
  flex: none;
  background: #e6f6ee;
  color: #057a4a;
  border-radius: 4px;
  padding: 0 4px;
  font-size: 10px;
  line-height: 16px;
}
.af-gnode-name {
  flex: 1;
  min-width: 0;
  font-weight: 600;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  cursor: text;
}
.af-gnode-actions {
  flex: none;
  display: flex;
  align-items: center;
  gap: 4px;
}
.af-del {
  border: none;
  background: none;
  color: #c0c4cc;
  cursor: pointer;
  font-size: 15px;
  line-height: 1;
  padding: 0 2px;
}
.af-del:hover {
  color: #e34d59;
}
.af-gnode-sum {
  margin-top: 3px;
  color: #6b7280;
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.af-gnode-off {
  margin-top: 3px;
  color: #ed7b2f;
  font-size: 10px;
}
.af-rename {
  flex: 1;
  min-width: 0;
  border: 1px solid #0052d9;
  border-radius: 4px;
  padding: 1px 4px;
  font-size: 12px;
  outline: none;
}

/* 多出口：一行一个，每行右端一个手柄。
   ⚠️ `.af-exit` **必须**是定位元素：手柄的 `.vue-flow__handle-right` 是
   `top:50%; right:0`，而 `top:50%` 相对**最近的定位祖先**解析。少了 position，
   锚点会一路落到 `.af-gnode` 上，于是**每个出口的手柄都跑到卡片的中线上、
   几个重合在一起**——表现是四个出口只有一个圆点，而且 `getClosestHandle`
   永远只命中第一个，**根本连不出「情形 2/3」**（2026-09-15 实测踩到）。
   有了它，手柄才落在各自那一行的中线上。
   `.af-exits` 用负外边距抵消卡片的左右内边距，让出口行一直延伸到卡片内沿——
   这样多出口的手柄才和单出口的落在**同一条竖线**上（否则会内缩 10px）。 */
.af-exits {
  margin: 4px -10px 0;
  border-top: 1px dashed #eceef1;
  padding-top: 2px;
}
.af-exit {
  position: relative;
  height: 20px;
  display: flex;
  align-items: center;
  justify-content: flex-end;
  /* 给手柄让位，别压住标签最后一个字：手柄中心落在行右边缘（= 卡片内沿）上，
     半径约 4.5px，留 10px 足够。 */
  padding-right: 10px;
}
.af-exit-label {
  color: #64748b;
  font-size: 11px;
}

/* 手柄本身：库默认 5px、灰底，在画布上几乎看不见，这里放大加色。
   注意库对非 connectable 的手柄给 pointer-events: none。 */
.af-handle {
  width: 9px;
  height: 9px;
  border: 1.5px solid #fff;
  background: #0052d9;
}
.af-handle-in {
  background: #94a3b8;
}

/* 上 / 下两个落点手柄：平时淡显，悬停节点或**正在拖连线**时变清晰——既让人发现
   「这两边也能连」，又不至于每个节点都挂三个圆点显得乱。
   ⚠️ **不要**改成 opacity: 0 藏起来：虽然照样能落点（命中判定用的是「手柄中心点
   与指针的距离」，与可见性无关），但用户根本不知道可以往那儿连，等于白加。 */
.af-handle-in-extra {
  opacity: 0.3;
  transition: opacity 0.12s;
}
.af-gnode:hover .af-handle-in-extra,
.af-connecting .af-handle-in-extra {
  opacity: 1;
}
</style>
